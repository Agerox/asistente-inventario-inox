"""Fichas como datos: extracción de composición, PREN y aplicaciones, y de un uso a los grados que valen.

Sin PDF ni red: los textos imitan la maquetación real de las fichas (símbolos y valores en una o dos líneas,
rangos con espacios, fórmulas de estabilizado), con cifras de prueba.
"""

import pytest

from asistente import herramientas, propiedades_fichas as pf
from asistente.datos_reto import InventarioReto
from tests.conftest import excel, fichas_prueba
from tests.test_asistente import ModeloGuionizado, dice, pide
from asistente.agente import Asistente

# Cr 16,5 + 3,3·2,0 = 23,1
TEXTO_316L = """1/2
ACERO INOXIDABLE AUSTENÍTICO AL Cr-Ni-Mo
ACX 240
COMPOSICIÓN
QUÍMICA C Si Mn P S Cr Ni Mo N ≤0,03 ≤0,75 ≤2,00 ≤0,045 ≤0,015 16,50-18,00 10,00-13,00 2,00-2,50 ≤0,10
APLICACIONES - Industria química y petroquímica
- Industria alimentaria, farmacéutica y textil
- Adornos arquitectónicos
CARACTERÍSTICAS
MECÁNICAS EN"""

# Símbolos y valores en dos líneas, rangos con espacios: Cr 18,0 -> PREN 18,0
TEXTO_304 = """COMPOSICIÓN
QUÍMICA C Si Mn P S Cr Ni N
≤0,07 ≤1,00 ≤2,00 ≤0,045 ≤0,015 18,00 -19,50 8,00 - 10,50 ≤0,10
APLICACIONES - Menaje
- Electrodomésticos
- Cubertería
CARACTERÍSTICAS"""

# Fórmula de estabilizado en Nb: no debe desplazar el N. Cr 17,5 + 3,3·2,0 + 16·0,02 = 24,4
TEXTO_444 = """COMPOSICIÓN
QUÍMICA C Si Mn P S Cr Mo Ti Nb N ≤0,025 ≤1,00 ≤1,00 ≤0,040 ≤0,015 17,50-19,50 2,0 - 2,5 ≤ 0,010 [0,26+7(C+N) A 0,80 0,02-0,03
APLICACIONES - Entre otras:
- Paneles solares
- Decoración y arquitectura.
CARACTERÍSTICAS"""

TEXTO_430 = """COMPOSICIÓN
QUÍMICA C Si Mn P S Cr Ni ≤0,04 ≤1,00 ≤1,00 ≤0,040 ≤0,015 16,00-18,00 ≤0,075
APLICACIONES - Electrodomésticos
- Decoración interior
CARACTERÍSTICAS"""


def test_composicion_y_pren_con_la_composicion_minima():
    c = pf.composicion(TEXTO_316L)
    assert c["Cr"] == (16.5, 18.0) and c["Mo"] == (2.0, 2.5) and c["N"] == (0.0, 0.10)
    assert pf.pren_minimo(c) == 23.1


def test_simbolos_y_valores_en_dos_lineas_y_rangos_con_espacios():
    c = pf.composicion(TEXTO_304)
    assert c["Cr"] == (18.0, 19.5) and c["Ni"] == (8.0, 10.5)
    assert pf.pren_minimo(c) == 18.0


def test_una_formula_no_desplaza_los_demas_elementos():
    # Antes, la «A» de la fórmula se leía como símbolo y el N recibía el valor de otro elemento.
    c = pf.composicion(TEXTO_444)
    assert "A" not in c and "Nb" not in c          # la fórmula queda sin dato
    assert c["Mo"] == (2.0, 2.5) and c["N"] == (0.02, 0.03)
    assert pf.pren_minimo(c) == 24.4


def test_si_no_cuadran_simbolos_y_valores_no_hay_dato():
    roto = TEXTO_316L.replace(" ≤0,10\n", "\n")    # falta el valor del N
    assert pf.composicion(roto) == {} and pf.pren_minimo({}) is None


def test_aplicaciones_sin_encabezado_ni_puntos():
    assert pf.aplicaciones(TEXTO_316L) == ["Industria química y petroquímica",
                                           "Industria alimentaria, farmacéutica y textil", "Adornos arquitectónicos"]
    assert pf.aplicaciones(TEXTO_444) == ["Paneles solares", "Decoración y arquitectura"]


def test_los_usos_se_reconocen_por_palabras_completas_y_sin_tildes():
    assert [u.uso for u in pf.usos_en("Barandilla en primera línea de PLAYA")] == [
        "ambiente marino", "arquitectura y decoración"]
    assert pf.usos_en("¿Tenéis chapa 304 de 2 mm?") == []
    assert pf.usos_en("una marmita") == []          # «mar» no salta dentro de otra palabra


def test_criterio_desconocido_no_carga(tmp_path):
    ruta = tmp_path / "usos.yaml"
    ruta.write_text("- uso: x\n  expresiones: [x]\n  criterio: {dureza_min: 3}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="dureza_min"):
        pf.cargar_usos(ruta)


# --- Sobre el inventario de prueba -----------------------------------------------------

TEXTOS = {"ACX240": TEXTO_316L, "ACX120": TEXTO_304, "ACX500": TEXTO_430}


@pytest.fixture
def inv_fichas(monkeypatch):
    """Inventario de prueba en el que cada ficha devuelve su texto (las que no están, sin composición)."""
    monkeypatch.setattr("asistente.fichas.texto_ficha",
                        lambda ruta: next((t for acx, t in TEXTOS.items() if acx in ruta), "Sin datos"))
    return InventarioReto(contenido=excel(), lista_fichas=fichas_prueba())


def test_playa_solo_da_grados_con_pren_suficiente_y_su_dato(inv_fichas):
    r = pf.grados_por_uso("barandilla junto al mar", pf.tabla(inv_fichas))
    marino = next(p for p in r["por_uso"] if p["uso"] == "ambiente marino")
    assert [g["en"] for g in marino["grados"]] == ["1.4404"]        # el 304 (PREN 18) y el 430 (16) no
    assert marino["grados"][0]["dato"] == "PREN mínimo 23.1 (≥ 23)"
    assert "(?)" in marino["fuente_criterio"]                        # umbral pendiente de confirmar
    assert r["cumplen_todos"] == ["1.4404"]                          # marino y arquitectura a la vez


def test_buscar_catalogo_devuelve_grados_por_uso_con_stock(inv_fichas):
    r, error = herramientas.ejecutar(inv_fichas, "buscar_catalogo", {"consulta": "fregadero para la cocina"})
    assert not error
    cocina = r["grados_por_uso"]["por_uso"][0]
    assert {g["en"] for g in cocina["grados"]} == {"1.4301", "1.4016"}
    stock = {g["en"]: g["en_stock"] for g in cocina["grados"]}
    assert stock["1.4016"] == {"bultos": 3, "kg": 14600}             # B-5, B-6 y B-8 del Excel de prueba
    assert cocina["grados"][0]["en"] == "1.4016"                     # primero el que más stock tiene
    assert "Recomienda solo grados de esta lista" in r["grados_por_uso"]["como_usarlo"]


def test_sin_uso_reconocido_no_hay_grados_por_uso(inv_fichas):
    r, _ = herramientas.ejecutar(inv_fichas, "buscar_catalogo", {"consulta": "chapa brillante"})
    assert "grados_por_uso" not in r


def test_conversacion_marina_cita_un_bulto_del_grado_que_da_la_ficha(inv_fichas):
    modelo = ModeloGuionizado(
        pide("buscar_catalogo", consulta="chapa para una barandilla junto al mar"),
        pide("buscar_stock", grado="316L", formato="chapa"),
        dice("Para exterior junto al mar, el 316L: su ficha da un PREN mínimo de 23,1. Hay chapa B-3 de 2 mm."))
    r = Asistente(modelo, inv_fichas).responder("chapa para una barandilla junto al mar")
    assert [p.herramienta for p in r.traza] == ["buscar_catalogo", "buscar_stock"]
    assert r.traza[0].resultado["grados_por_uso"]["cumplen_todos"] == ["1.4404"]
    assert r.verificada and r.validacion.citados == ["B-3"]
