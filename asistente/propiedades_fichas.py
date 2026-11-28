"""Fichas de Acerinox como datos: del texto del PDF a una tabla por grado, y de un uso a los grados que valen.

Prueba de concepto (26/11). Hasta ahora, ante «barandilla en primera línea de playa», el modelo elegía el grado
por lo que sabe y luego buscaba en la ficha algo que lo respaldara. Aquí el orden se invierte: el código lee las
fichas, las cruza con criterios revisados por el equipo (data/usos_fichas.yaml) y devuelve los grados que
cumplen, cada uno con el dato que lo justifica. El modelo elige entre ellos y lo explica.

Dos capas, separadas a propósito:
- Extracción (`extraer`): composición química, PREN y aplicaciones de cada ficha. Es código determinista y
  reproducible: no se copia ningún dato de Acerinox al repositorio, se calcula al leer los PDF.
- Criterios (`data/usos_fichas.yaml`): qué exige cada uso. Lo escribe y lo revisa una persona.

PREN (índice de resistencia a picaduras) = Cr + 3,3·Mo + 16·N. Se calcula con la composición MÍNIMA que
garantiza la ficha: es el valor conservador (el acero real puede tener más, nunca menos).

Uso para revisar la tabla:  python -m asistente.propiedades_fichas
"""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from . import config, dominio

RUTA_USOS = config.RAIZ / "data" / "usos_fichas.yaml"
CRITERIOS = {"pren_min", "aplicacion"}

_SECCIONES = ("CARACTERÍSTICAS", "PROPIEDADES", "RESISTENCIA", "CORROSIÓN", "SOLDADURA", "OXIDACIÓN",
              "MANTENIMIENTO", "TRATAMIENTO", "CONFORMADO", "ACABADO")


def _numero(texto: str) -> float:
    return float(texto.replace(",", "."))


_N = r"\d+(?:,\d+)?"
# Un valor de la tabla: fórmula de estabilizado (sin cifra útil), «≤0,03», «16,50-18,00» o «0,10».
_VALOR = re.compile(
    rf"(?P<formula>≥\s*{_N}\s*\([^)]*\)|\[[^\]]*?(?:\]\s*|\s+)[aA]\s+{_N}|{_N}\s*[x×]\s*C\s*-\s*{_N})"
    rf"|(?P<max>[≤<]\s*{_N})"
    rf"|(?P<rango>{_N}\s*(?:-|\ba\b)\s*{_N})"
    rf"|(?P<fijo>{_N})"
    r"|(?P<nada>-(?=\s|$))")   # «-»: la ficha no da valor para ese elemento


def composicion(texto: str) -> dict[str, tuple[float, float]]:
    """Elementos de la tabla «COMPOSICIÓN QUÍMICA» -> (mínimo, máximo) en %.

    El PDF da primero los símbolos y luego un valor por símbolo, en una o dos líneas: «≤0,03» (mínimo 0),
    «16,50-18,00», «17,00 -18,00» o «0,10 a 0,60» (rango). Los estabilizados traen fórmulas
    («[0,26+7(C+N) A 0,80», «≥ 5 (C+N)»): cuentan como un valor sin cifra, para no desplazar los demás.
    Si símbolos y valores no cuadran, se devuelve vacío: mejor sin dato que con un dato de otro elemento.
    """
    m = re.search(r"QU[IÍ]MICA\s+(.+?)(?=APLICACIONES|CARACTER[IÍ]STICAS|\Z)", texto, re.S)
    if not m:
        return {}
    cuerpo = m.group(1)
    # Símbolos: solo la cabecera, la serie inicial de símbolos antes del primer valor.
    cabecera = re.match(r"\s*((?:[A-Z][a-z]?\s+)+)", cuerpo)
    if not cabecera:
        return {}
    simbolos = cabecera.group(1).split()
    valores = list(_VALOR.finditer(cuerpo[cabecera.end():]))
    if len(simbolos) != len(valores):
        return {}
    salida = {}
    for simbolo, v in zip(simbolos, valores):
        cifras = [_numero(x) for x in re.findall(_N, v.group())]
        if v.lastgroup == "max":
            salida[simbolo] = (0.0, cifras[0])
        elif v.lastgroup == "rango":
            salida[simbolo] = (cifras[0], cifras[1])
        elif v.lastgroup == "fijo":
            salida[simbolo] = (cifras[0], cifras[0])
        # formula o nada: se deja fuera; ese elemento queda sin dato
    return salida


def pren_minimo(comp: dict[str, tuple[float, float]]) -> float | None:
    """Cr + 3,3·Mo + 16·N con los mínimos garantizados. None si la ficha no da el Cr."""
    if "Cr" not in comp:
        return None
    minimo = lambda e: comp.get(e, (0.0, 0.0))[0]
    return round(minimo("Cr") + 3.3 * minimo("Mo") + 16 * minimo("N"), 1)


def aplicaciones(texto: str) -> list[str]:
    """Lista con guiones de la sección APLICACIONES, hasta la sección siguiente."""
    m = re.search(r"APLICACIONES\s+(.+?)(?=\n\s*(?:" + "|".join(_SECCIONES) + r")\b|\Z)", texto, re.S)
    if not m:
        return []
    lista = [" ".join(a.split()).rstrip(".") for a in re.split(r"(?:^|\s)-\s+", m.group(1)) if a.strip()]
    return [a for a in lista if a.lower() != "entre otras:"]


def extraer(texto: str, meta: dict) -> dict:
    """Una fila de la tabla de fichas: identificación, datos calculados y de dónde salen."""
    comp = composicion(texto)
    return {"en": meta.get("en"), "aisi": meta.get("aisi"), "acx": meta.get("acx"), "familia": meta.get("familia"),
            "pren_min": pren_minimo(comp), "aplicaciones": aplicaciones(texto),
            "composicion": {e: list(v) for e, v in comp.items()}, "fichero": meta.get("fichero")}


def tabla(inv) -> list[dict]:
    """Tabla de todas las fichas del inventario. Una ficha ilegible se salta: no tumba la búsqueda."""
    ens = {g.en for g in inv.catalogo()}
    filas = []
    for meta in inv.fichas(ens):
        try:
            filas.append(extraer(inv.texto_ficha(meta["fichero"]), meta))
        except Exception:  # noqa: BLE001 - un PDF raro no debe impedir usar los demás
            continue
    return filas


# --- Usos y criterios ----------------------------------------------------------------

@dataclass(frozen=True)
class Uso:
    uso: str
    expresiones: tuple[str, ...]
    criterio: dict
    nota: str
    fuente: str


def _normal(texto: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", dominio.sin_tildes(texto).lower()).split())


@lru_cache(maxsize=4)
def cargar_usos(ruta: Path = RUTA_USOS) -> tuple[Uso, ...]:
    with open(ruta, encoding="utf-8") as f:
        datos = yaml.safe_load(f) or []
    usos = []
    for d in datos:
        desconocidos = set(d["criterio"]) - CRITERIOS
        if desconocidos:
            raise ValueError(f"Criterio desconocido en {ruta.name} ({d['uso']}): {sorted(desconocidos)}")
        usos.append(Uso(d["uso"], tuple(_normal(e) for e in d["expresiones"]), d["criterio"],
                        d.get("nota", ""), d.get("fuente", "")))
    return tuple(usos)


def usos_en(consulta: str, usos: tuple[Uso, ...] | None = None) -> list[Uso]:
    """Usos cuya expresión aparece en la frase, por palabras completas y sin tildes."""
    frase = f" {_normal(consulta)} "
    return [u for u in (usos if usos is not None else cargar_usos())
            if any(f" {e} " in frase for e in u.expresiones)]


def _cumple(fila: dict, criterio: dict) -> str | None:
    """El dato que justifica que la fila cumple el criterio, o None si no lo cumple."""
    motivos = []
    if "pren_min" in criterio:
        if fila["pren_min"] is None or fila["pren_min"] < criterio["pren_min"]:
            return None
        motivos.append(f"PREN mínimo {fila['pren_min']} (≥ {criterio['pren_min']})")
    if "aplicacion" in criterio:
        claves = [_normal(c) for c in criterio["aplicacion"]]
        citadas = [a for a in fila["aplicaciones"] if any(c in _normal(a) for c in claves)]
        if not citadas:
            return None
        motivos.append("aplicación en la ficha: " + "; ".join(citadas))
    return " · ".join(motivos)


def grados_por_uso(consulta: str, filas: list[dict], usos: tuple[Uso, ...] | None = None) -> dict | None:
    """Para cada uso de la frase, los grados cuya ficha cumple el criterio. Si hay varios usos,
    también los que cumplen todos a la vez. None si la frase no nombra ningún uso de la tabla."""
    encontrados = usos_en(consulta, usos)
    if not encontrados:
        return None
    por_uso = []
    for u in encontrados:
        grados: dict[str, dict] = {}   # por Euronorma: un grado puede tener varias fichas (ACX490 y ACX500)
        for f in filas:
            dato = _cumple(f, u.criterio)
            if not dato:
                continue
            if f["en"] in grados:
                grados[f["en"]]["acx"].append(f["acx"])
                grados[f["en"]]["aisi"] = grados[f["en"]]["aisi"] or f["aisi"]
                continue
            grados[f["en"]] = {"en": f["en"], "aisi": f["aisi"], "acx": [f["acx"]], "familia": f["familia"],
                               "dato": dato, "ficha": f["fichero"]}
        grados = list(grados.values())
        por_uso.append({"uso": u.uso, "criterio": u.nota, "fuente_criterio": u.fuente, "grados": grados})
    salida = {"por_uso": por_uso}
    if len(por_uso) > 1:
        comunes = set.intersection(*({g["en"] for g in p["grados"]} for p in por_uso))
        salida["cumplen_todos"] = sorted(comunes)
    return salida


if __name__ == "__main__":
    from .datos import crear_inventario

    filas = sorted(tabla(crear_inventario()), key=lambda f: (f["familia"] or "", -(f["pren_min"] or 0)))
    print(f"{len(filas)} fichas\n")
    print(f"{'EN':8} {'AISI':10} {'ACX':8} {'familia':13} {'PREN':>5}  aplicaciones")
    for f in filas:
        apl = "; ".join(f["aplicaciones"])
        print(f"{f['en'] or '':8} {f['aisi'] or '-':10} {f['acx'] or '':8} {f['familia'] or '':13} "
              f"{f['pren_min'] if f['pren_min'] is not None else '-':>5}  {apl[:90]}")
