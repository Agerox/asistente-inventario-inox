"""Diccionario coloquial -> tecnico (capa exacta de la interpretacion).

Busca en una frase las expresiones de data/diccionario.yaml ("brillante", "rollo",
"cuarto duro", "dieciocho ocho", "tubo") y devuelve los valores reales a los que
corresponden. Coincidencia por palabras completas, sin tildes ni mayusculas; si dos
expresiones se solapan gana la mas larga ("acabado normal" a "normal").
Ademas lee medidas dichas de palabra ("ocho decimas" = 0,8 mm). No usa IA.
"""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from . import config, dominio

RUTA_DICCIONARIO = config.RAIZ / "data" / "diccionario.yaml"
# seccion del YAML -> tipo de termino
TIPOS = {
    "acabados": "acabado", "temples": "temple", "formatos": "formato", "formatos_chapa": "medida_chapa",
    "grados": "grado", "familias": "familia", "propiedades": "propiedad", "operaciones": "operacion",
    "atributos": "atributo", "unidades": "unidad", "no_disponible": "no_disponible", "sin_datos": "sin_datos",
}
# Tipos cuyos valores son grados del catalogo
TIPOS_GRADO = {"grado", "familia", "propiedad"}

_NUMEROS = {"un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7,
            "ocho": 8, "nueve": 9, "diez": 10, "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15,
            "dieciseis": 16, "diecisiete": 17, "dieciocho": 18, "diecinueve": 19, "veinte": 20}
_NUM = r"(\d+(?:[.,]\d+)?|" + "|".join(sorted(_NUMEROS, key=len, reverse=True)) + r")"


@dataclass(frozen=True)
class Entrada:
    tipo: str
    valores: tuple[str, ...]
    expresion: str
    nota: str
    fuente: str


def _normal(texto: str) -> str:
    """Minusculas, sin tildes, signos como espacios (salvo / . - dentro de codigos)."""
    texto = dominio.sin_tildes(texto).lower()
    texto = re.sub(r"[^\w/.\-]+", " ", texto)
    return " ".join(texto.split())


@lru_cache(maxsize=4)
def cargar(ruta: Path = RUTA_DICCIONARIO) -> tuple[Entrada, ...]:
    """Entradas del diccionario, una por expresion."""
    with open(ruta, encoding="utf-8") as f:
        datos = yaml.safe_load(f)
    desconocidas = set(datos) - set(TIPOS)
    if desconocidas:
        raise ValueError(f"Secciones desconocidas en {ruta.name}: {sorted(desconocidas)}")
    entradas = []
    for seccion, tipo in TIPOS.items():
        for item in datos.get(seccion, []):
            for expresion in item["expresiones"]:
                entradas.append(Entrada(tipo, tuple(item.get("valores", [])), _normal(expresion),
                                        item.get("nota", ""), item.get("fuente", "")))
    return tuple(entradas)


def _numero(texto: str) -> float:
    return float(_NUMEROS[texto]) if texto in _NUMEROS else float(texto.replace(",", "."))


def medidas_habladas(frase: str) -> list[tuple[int, dict]]:
    """Medidas dichas de palabra: 'ocho decimas' = 0,8 mm; 'milimetro y medio' = 1,5 mm.

    Returns:
        [(posicion, termino)] con tipo 'medida'.
    """
    texto = dominio.sin_tildes(frase).lower()
    patrones = [
        (rf"\b{_NUM}\s+decimas?\b", lambda m: _numero(m.group(1)) / 10, "décimas de milímetro"),
        (rf"\b{_NUM}\s+(?:milimetros?|mm)\s+y\s+medio\b", lambda m: _numero(m.group(1)) + 0.5, None),
        (r"\b(?:un\s+)?milimetro\s+y\s+medio\b", lambda m: 1.5, None),
        (r"\bmedio\s+milimetro\b", lambda m: 0.5, None),
        (rf"\b{_NUM}\s+milimetros?\b", lambda m: _numero(m.group(1)), None),
    ]
    encontrados, ocupado = [], set()
    for patron, valor, nota in patrones:
        for m in re.finditer(patron, texto):
            if ocupado & set(range(m.start(), m.end())):
                continue
            ocupado |= set(range(m.start(), m.end()))
            mm = round(valor(m), 3)
            encontrados.append((m.start(), {
                "tipo": "medida", "expresion": m.group(0), "valores": [f"{mm:g} mm".replace(".", ",")],
                "nota": f"Medida dicha de palabra ({nota or 'milímetros'}). Suele ser el espesor: confirmarlo si hay duda.",
                "fuente": "uso habitual del sector"}))
    return encontrados


def interpretar(frase: str, entradas: tuple[Entrada, ...] | None = None) -> list[dict]:
    """Terminos del diccionario y medidas habladas que aparecen en la frase, en orden de aparicion.

    Args:
        frase: lo que escribe el comercial, tal cual.
        entradas: diccionario a usar (por defecto, data/diccionario.yaml).

    Returns:
        [{tipo, expresion, valores, nota, fuente}], sin solapes: gana la expresion mas larga.
    """
    entradas = entradas if entradas is not None else cargar()
    texto = f" {_normal(frase)} "
    ocupado = [False] * len(texto)
    encontrados = []
    for e in sorted(entradas, key=lambda e: -len(e.expresion)):
        for m in re.finditer(rf"(?<=\s){re.escape(e.expresion)}(?=\s)", texto):
            if any(ocupado[m.start():m.end()]):
                continue
            ocupado[m.start():m.end()] = [True] * (m.end() - m.start())
            encontrados.append((m.start(), {"tipo": e.tipo, "expresion": e.expresion, "valores": list(e.valores),
                                            "nota": e.nota, "fuente": e.fuente}))
    # Las medidas habladas no compiten con el diccionario: «decimas» como unidad sobra si ya hay medida.
    medidas = medidas_habladas(frase)
    if medidas:
        encontrados = [(p, t) for p, t in encontrados if not (t["tipo"] == "unidad" and "décima" in t["valores"][0])]
    terminos = [t for _, t in sorted(encontrados + medidas, key=lambda par: par[0])]
    return terminos
