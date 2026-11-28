"""Busqueda vectorial en las fichas del catalogo de Acerinox (capa de significado).

Para lo que no esta en el diccionario: usos y propiedades ("para escapes de coche",
"agua salada", "hornos a 1.000 grados"). Cada ficha se trocea por secciones, se
vectoriza una vez (python -m asistente.vectorizar) y se guarda en VECTORES_DIR.

No hay umbral fijo de similitud: con estos modelos las similitudes reales van de
0,25 a 0,65 y una frase absurda puede puntuar mas que una buena. Se devuelven los
mejores grados con la frase de la ficha que lo justifica, y decide el modelo.
"""

import json
import re
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path

import numpy as np

from . import config
from .datos import ErrorDatos

Embedder = Callable[[Sequence[str]], np.ndarray]

FICHERO_MATRIZ = "catalogo.npz"
FICHERO_TROZOS = "catalogo.json"
MAX_TROZO = 1500        # caracteres por trozo: las secciones largas se parten
MAX_EVIDENCIA = 450     # caracteres de evidencia que ve el modelo por trozo

# Titulos de seccion de las fichas (en el PDF pueden partirse en dos lineas).
SECCIONES = (
    "DESIGNACIÓN", "DESCRIPCIÓN", "COMPOSICIÓN QUÍMICA", "APLICACIONES", "CARACTERÍSTICAS MECÁNICAS",
    "PROPIEDADES MECÁNICAS", "PROPIEDADES FÍSICAS", "SOLDADURA", "CONFORMABILIDAD",
    "RESISTENCIA A LA CORROSIÓN", "CORROSIÓN POR PICADURAS", "CORROSIÓN INTERGRANULAR",
    "CORROSIÓN BAJO TENSIONES", "CORROSIÓN ATMOSFÉRICA", "CORROSIÓN GENERALIZADA", "CORROSIÓN INTERSTICIAL",
    "OXIDACIÓN EN CALIENTE", "MANTENIMIENTO SUPERFICIAL", "ESPECIFICACIONES",
)
# Fuera del indice: tablas de cifras (ruido) y SOLDADURA, que casi siempre es una tabla de
# electrodos y a veces dice "no se recomienda para soldar": una busqueda por significado no
# entiende la negacion y lo daria como bueno para soldar. "Bajo carbono, soldable" esta en DESCRIPCION.
_SIN_VECTORIZAR = {"DESIGNACIÓN", "COMPOSICIÓN QUÍMICA", "PROPIEDADES FÍSICAS", "MANTENIMIENTO SUPERFICIAL",
                   "SOLDADURA"}
_PATRON_SECCION = re.compile("|".join(re.escape(s).replace(r"\ ", r"\s+") for s in SECCIONES))


# --- Troceado ------------------------------------------------------------------------

def trocear_ficha(texto: str, meta: dict, nombre_grado: str) -> list[dict]:
    """Texto de una ficha -> trozos por seccion, cada uno con su cabecera de identificacion.

    Args:
        texto: texto completo de la ficha.
        meta: metadatos de la ficha (acx, en, familia, fichero).
        nombre_grado: nombre habitual del grado (304, 441...), del catalogo.

    Returns:
        [{acx, en, grado, familia, seccion, fichero, texto}]
    """
    plano = re.sub(r"\s+", " ", texto).strip()
    titulo = re.search(r"ACERO INOXIDABLE [A-ZÁÉÍÓÚÑ\- ]+?(?= ACX)", plano)
    cabecera = (f"{titulo.group(0).title() if titulo else 'Acero inoxidable'} {meta['acx']} · "
                f"grado {nombre_grado} (EN {meta['en']}) · {meta.get('familia') or ''}")
    cortes = [(m.start(), re.sub(r"\s+", " ", m.group(0))) for m in _PATRON_SECCION.finditer(plano)]
    trozos = []
    for (inicio, seccion), (fin, _) in zip(cortes, cortes[1:] + [(len(plano), "")]):
        if seccion in _SIN_VECTORIZAR:
            continue
        cuerpo = plano[inicio + len(seccion):fin].strip(" .:-")
        if seccion == "APLICACIONES":
            # Una aplicacion por trozo: en una lista larga, la ultima ("muelles") se diluye.
            partes = [a.strip(" .") for a in re.split(r"\s-\s|\.\s|^-\s", cuerpo) if len(a.strip(" .")) > 3]
            partes = [cuerpo] + partes   # la lista entera tambien, para consultas con varios usos
        else:
            partes = [cuerpo[i:i + MAX_TROZO] for i in range(0, len(cuerpo), MAX_TROZO)]
        for parte in partes:
            if len(parte) < 4 or (seccion != "APLICACIONES" and len(parte) < 20):
                continue
            trozos.append({"acx": meta["acx"], "en": meta["en"], "grado": nombre_grado,
                           "familia": meta.get("familia"), "seccion": seccion, "fichero": meta["fichero"],
                           "texto": f"{cabecera}. {seccion.capitalize()}: {parte}"})
    return trozos


# --- Embeddings ------------------------------------------------------------------------

def _contexto_tls() -> ssl.SSLContext:
    """Certificados de certifi: el Python de python.org en Mac no trae los del sistema y urllib
    fallaba con CERTIFICATE_VERIFY_FAILED (el SDK de Claude no lo nota porque ya usa certifi)."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _normalizar(matriz: np.ndarray) -> np.ndarray:
    matriz = np.asarray(matriz, dtype=np.float32)
    return matriz / np.linalg.norm(matriz, axis=1, keepdims=True)


def embedder_azure(lote: int = 64) -> Embedder:
    """Embeddings con el despliegue de Azure OpenAI de .env (vectores normalizados)."""
    if not (config.AZURE_OPENAI_ENDPOINT and config.AZURE_OPENAI_API_KEY):
        raise ErrorDatos("Faltan AZURE_OPENAI_ENDPOINT o AZURE_OPENAI_API_KEY en .env (embeddings).")
    url = (f"{config.AZURE_OPENAI_ENDPOINT.rstrip('/')}/openai/deployments/"
           f"{config.AZURE_OPENAI_EMBEDDING_DEPLOYMENT}/embeddings?api-version={config.AZURE_OPENAI_API_VERSION}")

    def embed(textos: Sequence[str]) -> np.ndarray:
        vectores = []
        for i in range(0, len(textos), lote):
            cuerpo = json.dumps({"input": list(textos[i:i + lote])}).encode()
            peticion = urllib.request.Request(url, data=cuerpo, headers={
                "api-key": config.AZURE_OPENAI_API_KEY, "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(peticion, timeout=60, context=_contexto_tls()) as r:
                    datos = json.loads(r.read())
            except urllib.error.HTTPError as e:
                raise ErrorDatos(f"Azure OpenAI (embeddings) respondió {e.code}: "
                                 f"{e.read().decode(errors='replace')[:200]}") from None
            except (urllib.error.URLError, OSError) as e:
                raise ErrorDatos(f"No hay conexión con Azure OpenAI (embeddings): {e}") from None
            vectores += [d["embedding"] for d in sorted(datos["data"], key=lambda d: d["index"])]
        return _normalizar(np.array(vectores))

    return embed


# --- Indice ------------------------------------------------------------------------------

class IndiceCatalogo:
    """Trozos de las fichas y sus vectores. Se construye una vez y se guarda en disco."""

    def __init__(self, trozos: list[dict], matriz: np.ndarray, modelo: str = "", fecha: str = ""):
        if len(trozos) != len(matriz):
            raise ErrorDatos("El índice vectorial está corrupto: trozos y vectores no cuadran.")
        self.trozos, self.matriz, self.modelo, self.fecha = trozos, matriz, modelo, fecha

    @classmethod
    def construir(cls, trozos: list[dict], embed: Embedder, modelo: str = "") -> "IndiceCatalogo":
        return cls(trozos, embed([t["texto"] for t in trozos]), modelo, datetime.now().isoformat(timespec="minutes"))

    def guardar(self, carpeta: Path) -> None:
        carpeta.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(carpeta / FICHERO_MATRIZ, matriz=self.matriz)
        (carpeta / FICHERO_TROZOS).write_text(json.dumps(
            {"modelo": self.modelo, "fecha": self.fecha, "trozos": self.trozos}, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def cargar(cls, carpeta: Path) -> "IndiceCatalogo":
        if not (carpeta / FICHERO_MATRIZ).exists():
            raise ErrorDatos(f"No hay índice vectorial en {carpeta}. Genéralo con: python -m asistente.vectorizar")
        datos = json.loads((carpeta / FICHERO_TROZOS).read_text(encoding="utf-8"))
        with np.load(carpeta / FICHERO_MATRIZ) as npz:
            matriz = npz["matriz"]
        return cls(datos["trozos"], matriz, datos.get("modelo", ""), datos.get("fecha", ""))

    def buscar(self, vector: np.ndarray, k: int = 3, evidencias: int = 2) -> list[dict]:
        """Los k grados mas afines (por Euronorma), cada uno con sus mejores trozos como evidencia."""
        similitudes = self.matriz @ vector
        grados: dict[str, dict] = {}
        for i in np.argsort(-similitudes):
            t, s = self.trozos[i], float(similitudes[i])
            g = grados.setdefault(t["en"], {"en": t["en"], "grado": t["grado"], "familia": t["familia"],
                                            "similitud": round(s, 3), "acx": [], "evidencias": []})
            if t["acx"] not in g["acx"]:
                g["acx"].append(t["acx"])
            textos = {e["texto"] for e in g["evidencias"]}
            fragmento = t["texto"][:MAX_EVIDENCIA]
            if len(g["evidencias"]) < evidencias and fragmento not in textos:
                g["evidencias"].append({"acx": t["acx"], "seccion": t["seccion"], "similitud": round(s, 3),
                                        "texto": fragmento})
            if len(grados) > k and all(len(x["evidencias"]) >= evidencias for x in list(grados.values())[:k]):
                break
        return list(grados.values())[:k]


class BuscadorCatalogo:
    """Une el indice guardado y el embedder de las consultas."""

    def __init__(self, indice: IndiceCatalogo, embed: Embedder):
        self.indice, self._embed = indice, embed

    def buscar(self, consulta: str, k: int = 3) -> list[dict]:
        return self.indice.buscar(self._embed([consulta])[0], k=k)
