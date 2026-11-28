"""Repositorio de datos: el contrato que usa el asistente.

El resto del codigo pide cosas en terminos de negocio ("busca bultos con estos
filtros") y recibe diccionarios. Solo hay un origen: los datos reales del reto
(Excel de inventario y catalogo de fichas), leidos de DATOS_DIR, que puede ser una
carpeta local o el volumen de Databricks. La implementacion esta en datos_reto.py.
"""

from typing import Protocol, runtime_checkable

from . import config
from .dominio import CatalogoGrados


class ErrorDatos(Exception):
    """Fallo al leer los datos (fichero que falta, columnas que no cuadran...)."""


@runtime_checkable
class Inventario(Protocol):
    """El contrato. Las herramientas solo usan estos metodos, nunca SQL ni rutas."""

    def buscar(self, grados: set[str] | None = None, formato: str | None = None,
               acabados: list[str] | None = None, espesor_min: float | None = None,
               espesor_max: float | None = None, ancho_min: float | None = None) -> list[dict]:
        """Bultos que cumplen todos los filtros (None = sin filtrar). `grados` son Euronormas."""
        ...

    def por_ids(self, ids) -> list[dict]:
        """Bultos por id, en el orden pedido. Los que no existen se omiten."""
        ...

    def valores(self, columna: str) -> list[str]:
        """Valores distintos de una columna de catalogo (formato, acabado, grado)."""
        ...

    def catalogo(self) -> CatalogoGrados:
        """Grados conocidos y sus designaciones (Euronorma, AISI, UNS, ACX)."""
        ...

    def fichas(self, grados: set[str]) -> list[dict]:
        """Metadatos de las fichas del catalogo de esas Euronormas."""
        ...

    def texto_ficha(self, fichero: str) -> str:
        """Texto de una ficha (por su campo 'fichero')."""
        ...

    def buscar_catalogo(self, consulta: str, k: int = 3) -> list[dict]:
        """Grados del catalogo mas afines a un uso o propiedad, con la frase de la ficha como evidencia.

        Lanza ErrorDatos si no hay indice vectorial.
        """
        ...

    def estado(self) -> dict:
        """De donde se han leido los datos y avisos de calidad, para la interfaz."""
        ...


def crear_inventario() -> Inventario:
    """El inventario real, leido de DATOS_DIR. Unico sitio que decide el origen."""
    from .datos_reto import InventarioReto  # import aqui: openpyxl solo hace falta al cargar

    datos_dir, origen = config.DATOS_DIR, f"carpeta local ({config.DATOS_DIR})"
    if config.ORIGEN_DATOS == "databricks":
        from .descarga_databricks import preparar_datos  # import aqui: el SDK solo hace falta con este origen
        datos_dir, origen = preparar_datos()
    inv = InventarioReto(datos_dir, hoja=config.HOJA_INVENTARIO)
    inv.anotar("origen_datos", origen)
    try:
        from .vectores import BuscadorCatalogo, IndiceCatalogo, embedder_azure

        vectores_dir = config.VECTORES_DIR
        if config.ORIGEN_DATOS == "databricks" and not config.VECTORES_DIR_FIJADO:
            from .descarga_databricks import preparar_vectores
            vectores_dir, origen_vectores = preparar_vectores()
            inv.anotar("origen_vectores", origen_vectores)
        inv.poner_buscador(BuscadorCatalogo(IndiceCatalogo.cargar(vectores_dir), embedder_azure()))
    except ErrorDatos as e:
        # Sin indice la app funciona igual (diccionario + fichas por grado); se avisa en el estado.
        inv.anotar("indice_vectorial", str(e))
    return inv
