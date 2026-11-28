"""Tests de la descarga de los datos del reto desde Databricks. Sin red: cliente falso."""

import io
from types import SimpleNamespace

import pytest

from asistente.datos import ErrorDatos
from asistente.descarga_databricks import nombre_limpio, preparar_datos, preparar_vectores, sincronizar, subir_carpeta

# Estructura como la del reto, con el acento roto tal como llega de Databricks.
ARBOL = {
    "Acerinox - Inventario Stock IndesiaHack 2026.xlsx": b"excel",
    "Cata╠ülogo de productos Acerinox/Ferri╠üticos/Inoxidable_ferritico_1.4016_AISI_430_ACX500.pdf": b"pdf",
}


class Abierto(io.BytesIO):
    pass


def _workspace(raiz, arbol, falla_en=None):
    """Cliente falso con la API del Workspace: list() por carpeta y download()."""
    def listar(ruta):
        hijos = {}
        for rel in arbol:
            completo = f"{raiz}/{rel}"
            if completo.startswith(ruta + "/"):
                siguiente = completo[len(ruta) + 1:].split("/")[0]
                es_dir = "/" in completo[len(ruta) + 1:]
                hijos[siguiente] = SimpleNamespace(path=f"{ruta}/{siguiente}",
                                                   object_type=SimpleNamespace(value="DIRECTORY" if es_dir else "FILE"))
        return list(hijos.values())

    def descargar(ruta, format=None):
        if falla_en and falla_en in ruta:
            raise ConnectionError("corte de red")
        return Abierto(arbol[ruta[len(raiz) + 1:]])

    return SimpleNamespace(workspace=SimpleNamespace(list=listar, download=descargar))


def _volumen(raiz, arbol):
    """Cliente falso con la API de ficheros de un volumen."""
    def listar(ruta):
        hijos = {}
        for rel in arbol:
            completo = f"{raiz}/{rel}"
            if completo.startswith(ruta + "/"):
                siguiente = completo[len(ruta) + 1:].split("/")[0]
                hijos[siguiente] = SimpleNamespace(path=f"{ruta}/{siguiente}",
                                                   is_directory="/" in completo[len(ruta) + 1:])
        return list(hijos.values())

    return SimpleNamespace(files=SimpleNamespace(
        list_directory_contents=listar,
        download=lambda ruta: SimpleNamespace(contents=Abierto(arbol[ruta[len(raiz) + 1:]]))))


def test_repara_los_acentos_rotos():
    assert nombre_limpio("Cata╠ülogo de productos Acerinox") == "Catálogo de productos Acerinox"


def test_descarga_del_workspace_con_nombres_reparados(tmp_path):
    raiz = "/Workspace/Shared/Dataset-acerinox"
    destino = tmp_path / "datos"
    assert sincronizar(destino, raiz, _workspace(raiz, ARBOL)) == 2
    assert (destino / "Acerinox - Inventario Stock IndesiaHack 2026.xlsx").read_bytes() == b"excel"
    pdf = destino / "Catálogo de productos Acerinox" / "Ferríticos" / "Inoxidable_ferritico_1.4016_AISI_430_ACX500.pdf"
    assert pdf.read_bytes() == b"pdf"


def test_descarga_de_un_volumen(tmp_path):
    raiz = "/Volumes/dat_hack_ac04/raw_sch/raw_vol/uploads/dataset-acerinox"
    destino = tmp_path / "datos"
    assert sincronizar(destino, raiz, _volumen(raiz, ARBOL)) == 2
    assert any(destino.glob("*.xlsx"))


def test_una_descarga_a_medias_no_rompe_la_copia_buena(tmp_path):
    raiz = "/Workspace/Shared/Dataset-acerinox"
    destino = tmp_path / "datos"
    sincronizar(destino, raiz, _workspace(raiz, ARBOL))
    with pytest.raises(ConnectionError):
        sincronizar(destino, raiz, _workspace(raiz, ARBOL, falla_en=".pdf"))
    assert (destino / "Acerinox - Inventario Stock IndesiaHack 2026.xlsx").read_bytes() == b"excel"


def test_sin_excel_no_se_da_por_buena(tmp_path):
    raiz = "/Workspace/Shared/otra-cosa"
    with pytest.raises(ErrorDatos, match="Excel"):
        sincronizar(tmp_path / "datos", raiz, _workspace(raiz, {"leeme.txt": b"x"}))


def test_si_databricks_no_responde_usa_la_ultima_copia_y_lo_dice(tmp_path):
    raiz = "/Workspace/Shared/Dataset-acerinox"
    destino = tmp_path / "datos"
    carpeta, nota = preparar_datos(destino, raiz, lambda: _workspace(raiz, ARBOL))
    assert carpeta == destino and nota.startswith("Databricks")

    def sin_red():
        raise ConnectionError("sin red")

    carpeta, nota = preparar_datos(destino, raiz, sin_red)
    assert carpeta == destino and nota.startswith("copia local") and "sin red" in nota


def test_sin_databricks_ni_copia_avisa(tmp_path):
    def sin_red():
        raise ConnectionError("sin red")

    with pytest.raises(ErrorDatos, match="no hay copia local"):
        preparar_datos(tmp_path / "vacia", "/Workspace/Shared/Dataset-acerinox", sin_red)


# --- Indice vectorial --------------------------------------------------------------------

VOL = "/Volumes/equipo/esquema/vol/vectores-catalogo"
INDICE = {"catalogo.npz": b"npz", "catalogo.json": b"{}"}


def test_el_indice_se_descarga_del_volumen(tmp_path):
    destino = tmp_path / "vectores"
    ruta, nota = preparar_vectores(destino, VOL, crear_cliente=lambda: _volumen(VOL, INDICE))
    assert (ruta / "catalogo.npz").read_bytes() == b"npz" and "Databricks" in nota


def test_sin_npz_la_descarga_no_vale_y_sin_copia_avisa(tmp_path):
    with pytest.raises(ErrorDatos, match="índice vectorial"):
        preparar_vectores(tmp_path / "v", VOL, crear_cliente=lambda: _volumen(VOL, {"catalogo.json": b"{}"}))


def test_si_databricks_falla_usa_el_indice_que_habia(tmp_path):
    destino = tmp_path / "vectores"
    preparar_vectores(destino, VOL, crear_cliente=lambda: _volumen(VOL, INDICE))

    def caido():
        raise ConnectionError("sin red")
    ruta, nota = preparar_vectores(destino, VOL, crear_cliente=caido)
    assert (ruta / "catalogo.npz").exists() and "copia local" in nota


def test_subir_solo_a_un_volumen_y_sobrescribiendo(tmp_path):
    (tmp_path / "catalogo.npz").write_bytes(b"npz")
    (tmp_path / "catalogo.json").write_bytes(b"{}")
    subidos = []
    cliente = SimpleNamespace(files=SimpleNamespace(
        upload=lambda ruta, f, overwrite: subidos.append((ruta, f.read(), overwrite))))
    assert subir_carpeta(tmp_path, VOL + "/", cliente) == 2
    assert sorted(subidos) == [(VOL + "/catalogo.json", b"{}", True), (VOL + "/catalogo.npz", b"npz", True)]
    # La carpeta compartida de la organizacion la ven todos los equipos: nunca se escribe ahi.
    with pytest.raises(ErrorDatos, match="volumen"):
        subir_carpeta(tmp_path, "/Workspace/Shared/Dataset-acerinox", cliente)
