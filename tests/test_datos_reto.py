"""Tests del adaptador del inventario real (Excel + catalogo de fichas).

Sin red ni ficheros reales: el Excel se construye en conftest.py con el formato real.
Uso:  python -m pytest tests/test_datos_reto.py
"""

import pytest
from conftest import CABECERA, FILAS, excel

from asistente import config
from asistente.datos import ErrorDatos, Inventario, crear_inventario
from asistente.datos_reto import InventarioReto, buscar_excel, euronormas, numero_es
from asistente.fichas import listar_fichas, metadatos_desde_nombre


@pytest.mark.parametrize("texto, numero", [
    ("1.500,0", 1500.0), ("3.000", 3000.0), ("6,00", 6.0), ("0,40", 0.4), ("-", None), (None, None), (12, 12.0),
])
def test_numero_en_formato_espanol(texto, numero):
    assert numero_es(texto) == numero


def test_numero_no_valido_da_error_claro():
    with pytest.raises(ErrorDatos, match="no válido"):
        numero_es("dos")


@pytest.mark.parametrize("texto, esperado", [
    ("4301/4307", ["1.4301", "1.4307"]), ("1.4404", ["1.4404"]), ("1.4310Mo", ["1.4310Mo"]), ("-", []),
])
def test_euronormas(texto, esperado):
    assert euronormas(texto) == esperado


def test_cumple_el_contrato(inv):
    assert isinstance(inv, Inventario)


def test_falta_una_columna(inv):
    sin_peso = [c for c in CABECERA if c != "Weight"]
    with pytest.raises(ErrorDatos, match="Weight"):
        InventarioReto(contenido=excel(filas=[f[:1] + f[2:] for f in FILAS], cabecera=sin_peso))


def test_falta_la_hoja():
    from openpyxl import Workbook
    import io
    libro, salida = Workbook(), io.BytesIO()
    libro.save(salida)
    with pytest.raises(ErrorDatos, match="DATA"):
        InventarioReto(contenido=salida.getvalue())


def test_estado_resume_y_avisa(inv):
    e = inv.estado()
    assert e["bultos"] == len(FILAS) and e["fichas"] == 9
    assert e["stock_total_kg"] == sum(f[1] for f in FILAS)
    assert "1.4310" in e["grados_sin_ficha"]            # 301 no tiene ficha en la prueba
    assert e["acabados_sin_reconocer"] == []


def test_valores_y_columnas_permitidas(inv):
    assert inv.valores("formato") == ["bobina", "chapa", "fleje"]
    with pytest.raises(ValueError):
        inv.valores("id; DROP TABLE inventario")


def test_fichas_por_euronorma(inv):
    assert [f["acx"] for f in inv.fichas({"1.4509"})] == ["ACX845"]
    assert inv.fichas({"1.4310"}) == []


def test_metadatos_desde_nombre_con_erratas_reales():
    m = metadatos_desde_nombre("Ferríticos/Inoxidable_ferritico_1.4512_AISI_409L_ASTM_S40910_AISI_800.pdf")
    assert (m["acx"], m["en"], m["aisi"], m["familia"]) == ("ACX800", "1.4512", "409L", "ferrítico")
    m = metadatos_desde_nombre("Ferríticos/Inoxiddable_ferritico_1.4510_AISI_430Ti_ASTM_S43035_ACX515.pdf")
    assert (m["acx"], m["aisi"]) == ("ACX515", "430Ti")
    m = metadatos_desde_nombre("Duplex/Inoxidable_duplex_1.4462_ASTM_2205_S31803_S32205_ACX900.pdf")
    assert m["nombre_duplex"] == "2205" and m["uns"] == ["S31803", "S32205"] and m["familia"] == "dúplex"
    m = metadatos_desde_nombre("Austeníticos/Inoxidable_austenitico_Refractario_1.4845_AISI_310S_ASTM_31008_ACX350.pdf")
    assert m["refractario"] and m["aisi"] == "310S"


def test_carpeta_de_datos(tmp_path, monkeypatch):
    with pytest.raises(ErrorDatos, match="DATOS_DIR"):
        buscar_excel(tmp_path)
    (tmp_path / "Acerinox - Inventario Stock.xlsx").write_bytes(excel())
    catalogo = tmp_path / "Catálogo de productos Acerinox" / "Ferríticos"
    catalogo.mkdir(parents=True)
    (catalogo / "Inoxidable_ferritico_1.4509_ASTM_S43940_ACX845.pdf").write_bytes(b"%PDF")
    assert [f["acx"] for f in listar_fichas(tmp_path)] == ["ACX845"]

    # crear_inventario lee de DATOS_DIR: la misma ruta vale en local y en el volumen de Databricks
    monkeypatch.setattr(config, "DATOS_DIR", tmp_path)
    inv = crear_inventario()
    assert inv.estado()["bultos"] == len(FILAS) and inv.estado()["fichas"] == 1
