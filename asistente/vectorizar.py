"""Genera el indice vectorial del catalogo de fichas. Se ejecuta una vez (y al cambiar las fichas).

Uso:
  python -m asistente.vectorizar          # lee DATOS_DIR, guarda en VECTORES_DIR

En Databricks, con DATOS_DIR apuntando al volumen, el indice queda guardado en el
propio volumen y no hay que subirlo a ningun sitio.
"""

import sys
import time

from . import config, fichas
from .datos import ErrorDatos
from .datos_reto import InventarioReto
from .vectores import IndiceCatalogo, embedder_azure, trocear_ficha


def construir_trozos(inv: InventarioReto, lista: list[dict]) -> list[dict]:
    """Trozos de todas las fichas, con el nombre habitual del grado sacado del catalogo."""
    trozos = []
    for f in lista:
        grado = inv.catalogo().grado(f["en"])
        trozos += trocear_ficha(fichas.texto_ficha(f["ruta"]), f, grado.nombre if grado else f["en"])
    return trozos


def main() -> int:
    inicio = time.perf_counter()
    try:
        lista = fichas.listar_fichas(config.DATOS_DIR)
        if not lista:
            raise ErrorDatos(f"No hay fichas PDF en {config.DATOS_DIR}. Revise DATOS_DIR.")
        inv = InventarioReto(config.DATOS_DIR, hoja=config.HOJA_INVENTARIO, lista_fichas=lista)
        trozos = construir_trozos(inv, lista)
        print(f"{len(lista)} fichas -> {len(trozos)} trozos. Calculando embeddings "
              f"({config.AZURE_OPENAI_EMBEDDING_DEPLOYMENT})...")
        indice = IndiceCatalogo.construir(trozos, embedder_azure(), modelo=config.AZURE_OPENAI_EMBEDDING_DEPLOYMENT)
        indice.guardar(config.VECTORES_DIR)
    except ErrorDatos as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    por_seccion: dict[str, int] = {}
    for t in trozos:
        por_seccion[t["seccion"]] = por_seccion.get(t["seccion"], 0) + 1
    print(f"Índice guardado en {config.VECTORES_DIR} ({indice.matriz.shape[0]} x {indice.matriz.shape[1]}) "
          f"en {time.perf_counter() - inicio:.1f} s")
    print("Trozos por sección:", ", ".join(f"{s} {n}" for s, n in sorted(por_seccion.items(), key=lambda x: -x[1])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
