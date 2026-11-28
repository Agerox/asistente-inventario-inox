"""Fichas tecnicas del catalogo de Acerinox: un PDF por producto ACX.

El nombre del fichero trae familia, Euronorma, AISI, UNS y codigo ACX, p. ej.
'Austeníticos/Inoxidable_austenitico_1.4404_AISI_316L_ASTM_S31603_ACX240.pdf'.
Es la fuente mas limpia de equivalencias. El texto del PDF se lee solo cuando se
pide y se guarda en memoria.
"""

import re
import unicodedata
from functools import lru_cache
from pathlib import Path, PurePath

CARPETA_CATALOGO = "Catálogo de productos Acerinox"
_FAMILIAS = {"austeniticos": "austenítico", "duplex": "dúplex", "ferriticos": "ferrítico",
             "martensiticos": "martensítico"}


def _sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")


def metadatos_desde_nombre(ruta: str | PurePath) -> dict:
    """Metadatos de una ficha a partir de su ruta relativa (carpeta de familia + fichero).

    Args:
        ruta: p. ej. 'Ferríticos/Inoxidable_ferritico_1.4512_AISI_409L_ASTM_S40910_AISI_800.pdf'.

    Returns:
        dict con acx, en, aisi, uns, nombre_duplex, familia, refractario y fichero.
    """
    p = PurePath(str(ruta).replace("\\", "/"))
    tokens = [t for t in re.split(r"[_\-]+", p.stem) if t]
    en = next((t for t in tokens if re.fullmatch(r"1\.4\d{3}", t)), None)

    acx = re.search(r"ACX\s?(\d{3})", p.stem, flags=re.I)
    if acx:
        acx = f"ACX{acx.group(1)}"
    elif tokens and re.fullmatch(r"\d{3}", tokens[-1]):  # '..._AISI_800' al final = ACX 800
        acx = f"ACX{tokens[-1]}"

    aisi = None
    for i, t in enumerate(tokens[:-1]):
        siguiente = tokens[i + 1]
        if t.upper() == "AISI" and re.fullmatch(r"\d{3}[A-Za-z]*", siguiente) and f"ACX{siguiente}" != acx:
            aisi = siguiente.upper().replace("TI", "Ti").replace("NB", "Nb").replace("MOV", "MoV")
            break

    uns = sorted({("S" + t) if t.isdigit() else t.upper() for t in tokens if re.fullmatch(r"S?\d{5}", t, re.I)})
    duplex = [t for i, t in enumerate(tokens) if re.fullmatch(r"2\d{3}", t) and i > 0 and tokens[i - 1].upper() == "ASTM"]
    carpeta = _sin_tildes(p.parent.name).lower()
    return {
        "acx": acx, "en": en, "aisi": aisi, "uns": uns,
        "nombre_duplex": duplex[0] if duplex else None,
        "familia": _FAMILIAS.get(carpeta, carpeta or None),
        "refractario": "refractario" in p.stem.lower(),
        "fichero": p.as_posix(),
    }


def listar_fichas(datos_dir: Path) -> list[dict]:
    """Metadatos de todas las fichas del catalogo, con la ruta absoluta en 'ruta'.

    Si la carpeta no existe devuelve una lista vacia: el inventario funciona sin catalogo.
    """
    carpeta = _carpeta_catalogo(datos_dir)
    if carpeta is None:
        return []
    fichas = []
    for pdf in sorted(carpeta.rglob("*.pdf")):
        meta = metadatos_desde_nombre(pdf.relative_to(carpeta))
        fichas.append(meta | {"ruta": str(pdf)})
    return fichas


def _carpeta_catalogo(datos_dir: Path) -> Path | None:
    exacta = datos_dir / CARPETA_CATALOGO
    if exacta.is_dir():
        return exacta
    # El zip trae los nombres en NFD o con otra codificacion: se busca por el comienzo.
    return next((d for d in datos_dir.glob("Cat*") if d.is_dir()), None) if datos_dir.is_dir() else None


@lru_cache(maxsize=64)
def texto_ficha(ruta: str) -> str:
    """Texto completo de un PDF del catalogo (espacios normalizados)."""
    from pypdf import PdfReader  # import aqui: solo hace falta al leer fichas

    lector = PdfReader(ruta)
    texto = "\n".join((pagina.extract_text() or "") for pagina in lector.pages)
    texto = texto.replace("©Madrid, 2023 ACERINOX, S.A. all rights reserved/by Cedinox0623", "")
    return re.sub(r"[ \t]+", " ", texto).strip()
