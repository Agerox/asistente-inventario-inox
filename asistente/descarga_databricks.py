"""Copia local de los datos del reto, descargada de Databricks al arrancar.

Con DATOS_ORIGEN=databricks la app baja la carpeta del reto (Excel del inventario,
Word de reglas y fichas del catalogo) a data/cache/ y el lector de siempre
(datos_reto.InventarioReto) la usa como si fuera una carpeta local. Asi cada
portatil trabaja con los datos de Databricks sin copiarlos a mano.

- Sirve una ruta del Workspace (/Workspace/Shared/...) o de un volumen (/Volumes/...).
- La descarga va a una carpeta temporal y solo sustituye a la copia buena si termina
  bien: un corte a medias no deja datos rotos.
- Si Databricks no responde, se usa la ultima copia buena y se dice (nota de estado).
"""

import shutil
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import config
from .datos import ErrorDatos


def nombre_limpio(nombre: str) -> str:
    """Los nombres llegaron con el acento roto ("Cata╠ülogo"): se reparan y quedan en NFC."""
    return unicodedata.normalize("NFC", nombre.replace("╠ü", "́"))


def _cliente_real():
    from databricks.sdk import WorkspaceClient  # import aqui: solo hace falta con este origen
    if not (config.DBX_HOST and config.DBX_TOKEN):
        raise ErrorDatos("Faltan DATABRICKS_HOST o DATABRICKS_TOKEN en .env")
    host = config.DBX_HOST.strip().removeprefix("https://").rstrip("/")
    return WorkspaceClient(host=f"https://{host}", token=config.DBX_TOKEN.strip())


def _ficheros_workspace(cliente, raiz: str):
    """(ruta en Databricks, ruta relativa) de todos los ficheros bajo una carpeta del Workspace."""
    from databricks.sdk.service.workspace import ExportFormat
    pendientes = [raiz]
    while pendientes:
        for obj in cliente.workspace.list(pendientes.pop()):
            if obj.object_type.value == "DIRECTORY":
                pendientes.append(obj.path)
            else:
                yield obj.path, obj.path[len(raiz):].lstrip("/"), \
                    lambda p=obj.path: cliente.workspace.download(p, format=ExportFormat.AUTO)


def _ficheros_volumen(cliente, raiz: str):
    """Lo mismo para una carpeta de un volumen de Unity Catalog."""
    pendientes = [raiz]
    while pendientes:
        for obj in cliente.files.list_directory_contents(pendientes.pop()):
            if obj.is_directory:
                pendientes.append(obj.path)
            else:
                yield obj.path, obj.path[len(raiz):].lstrip("/"), \
                    lambda p=obj.path: cliente.files.download(p).contents


def sincronizar(destino: Path, origen: str, cliente, exigir: str = "*.xlsx", que: str = "ningún Excel de inventario") -> int:
    """Descarga `origen` (Workspace o volumen) en `destino`. Devuelve cuantos ficheros bajo.
    Si al terminar no hay ningun fichero que case con `exigir`, la descarga no vale y no se toca nada."""
    origen = origen.rstrip("/")
    ficheros = _ficheros_volumen(cliente, origen) if origen.startswith("/Volumes/") \
        else _ficheros_workspace(cliente, origen)
    temporal = destino.with_name(destino.name + ".descargando")
    shutil.rmtree(temporal, ignore_errors=True)
    n = 0
    for _, relativa, abrir in ficheros:
        local = temporal.joinpath(*[nombre_limpio(p) for p in Path(relativa).parts])
        local.parent.mkdir(parents=True, exist_ok=True)
        with abrir() as datos:
            local.write_bytes(datos.read())
        n += 1
    if not any(temporal.glob(exigir)):
        shutil.rmtree(temporal, ignore_errors=True)
        raise ErrorDatos(f"En {origen} no hay {que}.")
    # Solo ahora se sustituye la copia buena: una descarga a medias no la toca.
    shutil.rmtree(destino, ignore_errors=True)
    temporal.rename(destino)
    return n


def preparar_datos(destino: Path = config.RUTA_CACHE_DATOS, origen: str = config.DBX_RUTA_DATOS,
                   crear_cliente: Callable = _cliente_real) -> tuple[Path, str]:
    """Carpeta de datos lista para leer y una nota que dice de donde salen."""
    try:
        n = sincronizar(destino, origen, crear_cliente())
        return destino, f"Databricks ({origen}), {n} ficheros, {datetime.now():%d/%m %H:%M}"
    except Exception as e:  # sin red, sin token o ruta mal: se intenta con la copia anterior
        if any(destino.glob("*.xlsx")):
            fecha = datetime.fromtimestamp(destino.stat().st_mtime)
            return destino, f"copia local del {fecha:%d/%m %H:%M}: Databricks no responde ({e})"
        raise ErrorDatos(f"No se han podido descargar los datos de Databricks ({e}) y no hay copia local.") from e


# --- Indice vectorial del catalogo ----------------------------------------------------
# Lleva el texto de las fichas: no va al repositorio. Se guarda en el volumen del equipo y se
# descarga igual que los datos. Para subirlo despues de regenerarlo (python -m asistente.vectorizar):
#     python -m asistente.descarga_databricks subir-vectores data/vectores

def preparar_vectores(destino: Path = config.RUTA_CACHE_VECTORES, origen: str = config.DBX_RUTA_VECTORES,
                      crear_cliente: Callable = _cliente_real) -> tuple[Path, str]:
    """Carpeta con el indice vectorial lista para cargar y una nota de donde sale."""
    try:
        n = sincronizar(destino, origen, crear_cliente(), exigir="*.npz", que="índice vectorial (catalogo.npz)")
        return destino, f"Databricks ({origen}), {n} ficheros, {datetime.now():%d/%m %H:%M}"
    except Exception as e:
        if any(destino.glob("*.npz")):
            fecha = datetime.fromtimestamp(destino.stat().st_mtime)
            return destino, f"copia local del {fecha:%d/%m %H:%M}: Databricks no responde ({e})"
        raise ErrorDatos(f"No se ha podido descargar el índice vectorial de Databricks ({e}) "
                         "y no hay copia local.") from e


def subir_carpeta(carpeta: Path, destino: str, cliente) -> int:
    """Sube los ficheros de `carpeta` a una carpeta de un volumen, sobrescribiendo. Devuelve cuantos."""
    if not destino.startswith("/Volumes/"):
        raise ErrorDatos("Solo se sube a un volumen del equipo (/Volumes/...), nunca a la carpeta compartida.")
    n = 0
    for fichero in sorted(Path(carpeta).iterdir()):
        if fichero.is_file():
            with open(fichero, "rb") as f:
                cliente.files.upload(f"{destino.rstrip('/')}/{fichero.name}", f, overwrite=True)
            n += 1
    return n


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 3 or sys.argv[1] != "subir-vectores":
        raise SystemExit("Uso: python -m asistente.descarga_databricks subir-vectores <carpeta con catalogo.npz>")
    total = subir_carpeta(Path(sys.argv[2]), config.DBX_RUTA_VECTORES, _cliente_real())
    print(f"Subidos {total} ficheros a {config.DBX_RUTA_VECTORES}")
