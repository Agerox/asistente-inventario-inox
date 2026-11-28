"""Datos de prueba: un Excel minimo con el FORMATO REAL del inventario de Acerinox.

Solo para los tests (sin red ni ficheros). La aplicacion nunca usa estos datos:
siempre lee el Excel real de DATOS_DIR. Cada fila esta pensada para un caso concreto.
"""

import io

import pytest
from openpyxl import Workbook

from asistente.datos_reto import COL, InventarioReto
from asistente.fichas import metadatos_desde_nombre

CABECERA = list(COL.values())

# ID, Weight, AISI, Euronorma, Sup.Finish, Inf.Finish, Paper, Gauge, Gauge Min, Gauge Max, Width, Quantity, Lenght
FILAS = [
    (1, 1200, "304L/304", "4301/4307", "2B", "2B", "N", "2,00", "-", "-", "1.500,0", 8, "3.000"),   # chapa exacta
    (2, 900, "304L/304", "4301/4307", "2B", "2B", "Y", "2,00", "1,95", "2,02", "1.500,0", 3, "3.000"),
    (3, 1215, "316L", "1.4404", "2B", "2B", "Y", "2,00", "-", "-", "1.000,0", 5, "2.000"),          # chapa 316L
    (4, 8000, "316L", "1.4404", "2B", "2B", "N", "3,00", "-", "-", "1.250,0", 2, "-"),              # bobina 316L
    (5, 5000, "430", "1.4016", "BA", "BA", "N", "0,50", "-", "-", "1.000,0", 7, "-"),               # bobina 430 BA
    (6, 600, "430", "1.4016", "BA", "BA", "N", "0,50", "-", "-", "110,0", 4, "-"),                  # fleje (<300 mm)
    (7, 1556, "441", "1.4509", "2B", "2B", "N", "0,80", "-", "-", "190,0", 1, "-"),                 # fleje 441
    (8, 9000, "430", "1.4016", "NR.1", "NR.1", "N", "4,00", "-", "-", "1.250,0", 9, "-"),           # bobina No.1
    (9, 700, "301", "1.4310", "1/4 HT", "1/4 HT", "N", "0,40", "-", "-", "300,0", 6, "-"),          # temple
    (10, 3000, "2205", "1.4462", "2B", "2B", "N", "3,00", "-", "-", "2.000,0", 1, "6.000"),         # duplex
    (11, 2500, "-", "1.4482", "2B", "2B", "N", "1,50", "-", "-", "1.250,0", 3, "-"),                # sin AISI
    (12, 1100, "316L", "1.4404", "2B", "2B", "N", "1,50", "-", "-", "1.000,0", 2, "2.000"),         # 316L 1,5 mm
    (13, 950, "304", "1.4301", "SCOTCH BRT", "2B", "N", "1,00", "-", "-", "1.250,0", 2, "2.500"),   # Scotch Brite
]

# Nombres reales de fichas del catalogo (solo el nombre: los PDF no estan en el repo)
FICHAS = [
    "Austeníticos/Inoxidable_austenitico_1.4301_AISI_304_ASTM_S30400_ACX120.pdf",
    "Austeníticos/Inoxidable_austenitico_1.4307_AISI_304L_ASTM_30403_ACX160.pdf",
    "Austeníticos/Inoxidable_austenitico_1.4404_AISI_316L_ASTM_S31603_ACX240.pdf",
    "Austeníticos/Inoxidable_austenitico_1.4401_AISI_316_ASTM_S31600_ACX250.pdf",
    "Duplex/Inoxidable_duplex_1.4462_ASTM_2205_S31803_S32205_ACX900.pdf",
    "Duplex/Inoxidable_duplex_1.4482_ASTM_2001_S32001_ACX920.pdf",
    "Ferríticos/Inoxidable_ferritico_1.4016_AISI_430_ASTM_S43000_ACX500.pdf",
    "Ferríticos/Inoxidable_ferritico_1.4509_ASTM_S43940_ACX845.pdf",
    "Ferríticos/Inoxidable_ferritico_1.4512_AISI_409L_ASTM_S40910_AISI_800.pdf",
]
TEXTO_FICHA = "ACERO INOXIDABLE FERRÍTICO ACX 845 ... APLICACIONES Sistemas de escape de automoción"


def excel(filas=FILAS, cabecera=CABECERA) -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.title = "DATA"
    hoja.append(cabecera)
    for fila in filas:
        hoja.append(list(fila))
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()


def fichas_prueba() -> list[dict]:
    return [metadatos_desde_nombre(n) | {"ruta": f"/no/existe/{n}"} for n in FICHAS]


@pytest.fixture
def inv(monkeypatch):
    """Inventario de prueba. Las fichas devuelven un texto fijo (no hay PDF en los tests)."""
    monkeypatch.setattr("asistente.fichas.texto_ficha", lambda ruta: TEXTO_FICHA)
    return InventarioReto(contenido=excel(), lista_fichas=fichas_prueba())


@pytest.fixture(autouse=True)
def _sin_comerciales_del_entorno(monkeypatch):
    """Los tests no dependen del .env de la maquina: sin comerciales de demo salvo que el test los pase."""
    from asistente import config

    monkeypatch.setattr(config, "DEMO_COMERCIALES", [])


@pytest.fixture(autouse=True)
def datos_de_carpeta(monkeypatch):
    # Los tests leen sus propios datos de prueba: el DATOS_ORIGEN del .env de cada
    # uno (p. ej. databricks) no debe hacer que descarguen nada ni que cambie su resultado.
    from asistente import config
    monkeypatch.setattr(config, "ORIGEN_DATOS", "carpeta")


@pytest.fixture(autouse=True)
def acceso_por_perfiles(monkeypatch):
    # Con ACCESO=libre en el .env (demo) los tests de perfiles y cuotas fallarian:
    # se prueban siempre con el valor por defecto; el modo libre lo pide su test.
    from asistente import config
    monkeypatch.setattr(config, "ACCESO", "perfiles")
