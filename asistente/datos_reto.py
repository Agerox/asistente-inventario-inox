"""Adaptador del inventario real del reto: el Excel de Acerinox y su catalogo de fichas.

Al crearse:
1. Lee el Excel de DATOS_DIR (carpeta local o volumen de Databricks: es un fichero normal).
2. Lo traduce al esquema interno (numeros en formato espanol, acabados normalizados,
   formato deducido de las medidas, Euronormas separadas en los grados dobles).
3. Lo carga en una base SQLite en memoria, de solo lectura para el resto del codigo.
4. Construye el catalogo de grados con los nombres de las fichas y los pares
   Euronorma/AISI del propio Excel.

El Excel no trae almacen, precio, margen, rotacion ni reservas: no existen en el sistema.
Cada fila es un bulto fisico; su stock es su peso (`Weight`, kg). `Quantity` se
conserva como dato informativo y no se usa en calculos (significado pendiente del mentor).
"""

import io
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from . import dominio, fichas
from .datos import ErrorDatos
from .dominio import CatalogoGrados

# Columnas del Excel (hoja DATA). Si Acerinox cambia un nombre, se cambia aqui.
COL = {
    "id": "ID",
    "peso": "Weight",
    "aisi": "AISI",
    "en": "Euronorma",
    "acabado_sup": "Euronorma Sup.Finish",
    "acabado_inf": "Euronorma Inf.Finish",
    "papel": "Paper",
    "espesor": "Gauge",
    "espesor_min": "Gauge Min",
    "espesor_max": "Gauge Max",
    "ancho": "Width",
    "cantidad": "Quantity",
    "largo": "Lenght (Solo para chapas)",
}
PREFIJO_ID = "B-"   # el ID es un numero; "B-1234" no se confunde con kilos o milimetros
ESPESOR_MAX_PLAUSIBLE_MM = 20  # por encima se avisa (hay bultos de 45 mm: revisar con el mentor)

_ESQUEMA = """
CREATE TABLE inventario (
    id TEXT PRIMARY KEY, grado TEXT, en TEXT, norma TEXT, formato TEXT,
    acabado TEXT, acabado_inferior TEXT, acabado_original TEXT, temple TEXT,
    espesor_mm REAL, espesor_tol_min_mm REAL, espesor_tol_max_mm REAL,
    ancho_mm REAL, largo_mm REAL, stock_kg REAL, papel INTEGER, cantidad_excel INTEGER);
CREATE TABLE bulto_en (id TEXT, en TEXT);
CREATE INDEX ix_bulto_en ON bulto_en (en);
"""
_COLUMNAS = ("id", "grado", "en", "norma", "formato", "acabado", "acabado_inferior", "acabado_original",
             "temple", "espesor_mm", "espesor_tol_min_mm", "espesor_tol_max_mm", "ancho_mm", "largo_mm",
             "stock_kg", "papel", "cantidad_excel")


# --- Traduccion del Excel (funciones puras, se prueban sin ficheros) -----------------

def numero_es(valor) -> float | None:
    """Numero en formato espanol: punto de miles y coma decimal ('1.500,0' -> 1500.0).

    Cuidado: '2.000' en este Excel son dos mil milimetros, no dos. '-' o vacio = sin dato.
    """
    if valor is None:
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    texto = str(valor).strip()
    if texto in ("", "-"):
        return None
    try:
        return float(texto.replace(".", "").replace(",", "."))
    except ValueError:
        raise ErrorDatos(f"Número no válido en el inventario: {valor!r}") from None


def _texto(valor) -> str:
    return "" if valor is None else str(valor).strip()


def euronormas(valor) -> list[str]:
    """'4301/4307' -> ['1.4301', '1.4307'] · '1.4404' -> ['1.4404'] · '1.4310Mo' se conserva."""
    resultado = []
    for parte in _texto(valor).split("/"):
        parte = parte.strip()
        if not parte or parte == "-":
            continue
        if re.fullmatch(r"4\d{3}\w*", parte):
            parte = "1." + parte
        resultado.append(parte)
    return resultado


def filas_desde_excel(contenido: bytes, hoja: str = "DATA") -> list[dict]:
    """Traduce el Excel al esquema interno. Cada fila incluye 'ens' (lista de Euronormas)."""
    from openpyxl import load_workbook  # import aqui: solo hace falta al cargar

    libro = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    if hoja not in libro.sheetnames:
        raise ErrorDatos(f"El Excel no tiene la hoja {hoja!r}. Hojas: {', '.join(libro.sheetnames)}")
    filas = libro[hoja].iter_rows(values_only=True)
    cabecera = [_texto(c) for c in next(filas)]
    faltan = [c for c in COL.values() if c not in cabecera]
    if faltan:
        raise ErrorDatos(f"Faltan columnas en el Excel: {', '.join(faltan)}")
    pos = {clave: cabecera.index(nombre) for clave, nombre in COL.items()}

    bultos = []
    for fila in filas:
        if fila is None or fila[pos["id"]] in (None, ""):
            continue
        v = {clave: fila[i] for clave, i in pos.items()}
        aisi, ens = _texto(v["aisi"]), euronormas(v["en"])
        largo, ancho = numero_es(v["largo"]), numero_es(v["ancho"])
        acabado, temple_sup = dominio.acabado_y_temple(v["acabado_sup"])
        acabado_inf, temple_inf = dominio.acabado_y_temple(v["acabado_inf"])
        cantidad = numero_es(v["cantidad"])
        bultos.append({
            "id": f"{PREFIJO_ID}{int(numero_es(v['id']))}",
            "grado": aisi if aisi not in ("", "-") else "/".join(ens),
            "en": "/".join(ens),
            "ens": ens,
            "norma": " · ".join(d for d in (aisi, "/".join(ens)) if d and d != "-"),
            "formato": dominio.formato_de_bulto(largo, ancho),
            "acabado": acabado,
            "acabado_inferior": acabado_inf,
            "acabado_original": _texto(v["acabado_sup"]) or None,
            "temple": temple_sup or temple_inf,
            "espesor_mm": numero_es(v["espesor"]),
            "espesor_tol_min_mm": numero_es(v["espesor_min"]),
            "espesor_tol_max_mm": numero_es(v["espesor_max"]),
            "ancho_mm": ancho,
            "largo_mm": largo,
            "stock_kg": numero_es(v["peso"]),
            "papel": {"Y": 1, "N": 0}.get(_texto(v["papel"]).upper()),
            "cantidad_excel": int(cantidad) if cantidad is not None else None,
        })
    libro.close()
    if not bultos:
        raise ErrorDatos("El Excel del inventario no tiene filas.")
    return bultos


def _base_en_memoria(bultos: list[dict]) -> sqlite3.Connection:
    con = sqlite3.connect(":memory:", check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(_ESQUEMA)
    con.executemany(f"INSERT INTO inventario ({', '.join(_COLUMNAS)}) VALUES ({', '.join('?' * len(_COLUMNAS))})",
                    [tuple(b[c] for c in _COLUMNAS) for b in bultos])
    con.executemany("INSERT INTO bulto_en VALUES (?, ?)", [(b["id"], en) for b in bultos for en in b["ens"]])
    con.commit()
    # A partir de aqui nadie puede escribir: el asistente no modifica el inventario.
    con.execute("PRAGMA query_only = ON")
    return con


def buscar_excel(datos_dir: Path) -> Path:
    """El Excel del inventario dentro de la carpeta de datos."""
    candidatos = sorted(datos_dir.glob("*.xlsx")) if datos_dir.is_dir() else []
    preferido = [c for c in candidatos if "inventario" in c.name.lower()]
    if not (preferido or candidatos):
        raise ErrorDatos(f"No se encuentra el Excel del inventario en {datos_dir}. "
                         "Revise DATOS_DIR en .env (carpeta local o volumen de Databricks).")
    return (preferido or candidatos)[0]


# --- Adaptador ------------------------------------------------------------------

class InventarioReto:
    """Cumple el contrato `Inventario` con el Excel real cargado en memoria."""

    def __init__(self, datos_dir: Path | None = None, hoja: str = "DATA", contenido: bytes | None = None,
                 lista_fichas: list[dict] | None = None):
        """Carga el inventario.

        Args:
            datos_dir: carpeta con el Excel y el catalogo (local o volumen de Databricks).
            hoja: hoja del Excel con el inventario.
            contenido: bytes del Excel. Si se da, no se lee de disco (lo usan los tests).
            lista_fichas: metadatos de fichas. Si no se da, se listan las de datos_dir.
        """
        origen = "memoria (tests)"
        if contenido is None:
            if datos_dir is None:
                raise ErrorDatos("Hace falta datos_dir o contenido.")
            ruta = buscar_excel(Path(datos_dir))
            contenido, origen = ruta.read_bytes(), str(ruta)
        bultos = filas_desde_excel(contenido, hoja)
        self._fichas = lista_fichas if lista_fichas is not None else (
            fichas.listar_fichas(Path(datos_dir)) if datos_dir is not None else [])
        # Pares Euronorma/AISI solo de bultos con un unico grado: en los dobles no se sabe que va con que.
        pares = sorted({(b["ens"][0], b["grado"]) for b in bultos
                        if len(b["ens"]) == 1 and b["grado"] != b["ens"][0]})
        self._catalogo = dominio.construir_catalogo(self._fichas, pares)
        self._con = _base_en_memoria(bultos)
        self._cerrojo = threading.Lock()
        self._buscador = None   # busqueda vectorial en las fichas (vectores.BuscadorCatalogo)
        self._estado = self._informe(bultos, origen)

    def poner_buscador(self, buscador) -> None:
        """Conecta la busqueda vectorial del catalogo (lo hace crear_inventario si hay indice)."""
        self._buscador = buscador
        self._estado["indice_vectorial"] = f"{len(buscador.indice.trozos)} trozos ({buscador.indice.fecha})"

    def anotar(self, clave: str, valor) -> None:
        """Anade un aviso al estado (p. ej. por que no hay indice vectorial)."""
        self._estado[clave] = valor

    # --- Contrato Inventario ---------------------------------------------------

    def buscar(self, grados=None, formato=None, acabados=None, espesor_min=None,
               espesor_max=None, ancho_min=None) -> list[dict]:
        cond, params = [], []
        if grados:
            cond.append(f"id IN (SELECT id FROM bulto_en WHERE en IN ({','.join('?' * len(grados))}))")
            params += sorted(grados)
        if formato is not None:
            cond.append("formato = ?")
            params.append(formato)
        if acabados:
            cond.append(f"acabado IN ({','.join('?' * len(acabados))})")
            params += list(acabados)
        for columna, operador, valor in (("espesor_mm", ">=", espesor_min), ("espesor_mm", "<=", espesor_max),
                                         ("ancho_mm", ">=", ancho_min)):
            if valor is not None:
                cond.append(f"{columna} {operador} ?")
                params.append(valor)
        # Los valores van siempre como parametros (?), nunca pegados al texto del SQL.
        sql = "SELECT * FROM inventario" + (" WHERE " + " AND ".join(cond) if cond else "")
        return self._consulta(sql + " ORDER BY CAST(substr(id, 3) AS INTEGER)", params)

    def por_ids(self, ids) -> list[dict]:
        ids = list(dict.fromkeys(ids))
        if not ids:
            return []
        filas = self._consulta(f"SELECT * FROM inventario WHERE id IN ({','.join('?' * len(ids))})", ids)
        encontrados = {f["id"]: f for f in filas}
        return [encontrados[i] for i in ids if i in encontrados]

    def valores(self, columna: str) -> list[str]:
        if columna not in {"grado", "formato", "acabado", "temple"}:
            raise ValueError(f"columna no permitida: {columna}")
        return [f[columna] for f in self._consulta(
            f"SELECT DISTINCT {columna} FROM inventario WHERE {columna} IS NOT NULL ORDER BY 1", [])]

    def catalogo(self) -> CatalogoGrados:
        return self._catalogo

    def fichas(self, grados: set[str]) -> list[dict]:
        return [f for f in self._fichas if f.get("en") in grados]

    def texto_ficha(self, fichero: str) -> str:
        ficha = next((f for f in self._fichas if f["fichero"] == fichero), None)
        if ficha is None or "ruta" not in ficha:
            raise ErrorDatos(f"No hay ficha {fichero!r}.")
        return fichas.texto_ficha(ficha["ruta"])

    def buscar_catalogo(self, consulta: str, k: int = 3) -> list[dict]:
        if self._buscador is None:
            raise ErrorDatos("No hay índice vectorial del catálogo. Genéralo con: python -m asistente.vectorizar")
        return self._buscador.buscar(consulta, k)

    def estado(self) -> dict:
        return dict(self._estado)

    # --- Interno ----------------------------------------------------------------

    def _consulta(self, sql: str, params) -> list[dict]:
        with self._cerrojo:  # una conexion compartida entre hilos del servidor
            return [dict(f) for f in self._con.execute(sql, params)]

    def _informe(self, bultos: list[dict], origen: str) -> dict:
        """Avisos de calidad de los datos: se ensenan, no se corrigen en silencio."""
        reconocidos = set(dominio.acabados_validos())
        con_ficha = {f["en"] for f in self._fichas}
        return {
            "origen": origen,
            "fecha": datetime.now().isoformat(timespec="minutes"),
            "bultos": len(bultos),
            "stock_total_kg": round(sum(b["stock_kg"] or 0 for b in bultos)),
            "fichas": len(self._fichas),
            "grados": len(self._catalogo),
            "grados_sin_ficha": sorted({en for b in bultos for en in b["ens"]} - con_ficha),
            "acabados_sin_reconocer": sorted({b["acabado"] for b in bultos if b["acabado"]} - reconocidos),
            "espesores_dudosos": sorted({b["espesor_mm"] for b in bultos
                                         if (b["espesor_mm"] or 0) > ESPESOR_MAX_PLAUSIBLE_MM}),
        }
