"""Tests del motor de reglas de transformacion con los ejemplos LITERALES del Word de reglas.

«B 160 2B 2x1550» = bobina de ACX160 (304L, EN 1.4307), acabado 2B, 2 mm x 1550 mm.
Tambien las transformaciones imposibles: el motor nunca debe proponerlas.
"""

import pytest
from conftest import excel, fichas_prueba

from asistente import herramientas
from asistente.datos_reto import InventarioReto

# ID, Weight, AISI, Euronorma, Sup, Inf, Paper, Gauge, Min, Max, Width, Quantity, Lenght
FILAS_WORD = [
    (1, 8000, "304L", "1.4307", "2B", "2B", "N", "2,00", "-", "-", "1.550,0", 1, "-"),         # B 160 2B 2x1550
    (2, 9000, "304L", "1.4307", "2B", "2B", "N", "4,00", "-", "-", "1.550,0", 1, "-"),         # B 160 2B 4x1550
    (3, 9500, "304L", "1.4307", "NR.1", "NR.1", "N", "8,00", "-", "-", "1.550,0", 1, "-"),     # B 160 N1 8x1550
    (4, 7000, "304L", "1.4307", "BA", "BA", "N", "4,00", "-", "-", "1.550,0", 1, "-"),         # BA: no se lamina
    (5, 2000, "304L", "1.4307", "2B", "2B", "N", "4,00", "-", "-", "1.500,0", 1, "3.000"),     # chapa: no se lamina
    (6, 1100, "304L", "1.4307", "2B", "2B", "N", "2,00", "-", "-", "1.250,0", 1, "2.500"),     # chapa pequena
    (7, 8800, "316L", "1.4404", "2B", "2B", "N", "4,00", "-", "-", "1.550,0", 1, "-"),         # otro grado
]


@pytest.fixture
def inv():
    return InventarioReto(contenido=excel(FILAS_WORD), lista_fichas=fichas_prueba())


def proponer(inv, **pedido) -> dict:
    r, error = herramientas.ejecutar(inv, "proponer_transformaciones", pedido)
    assert not error, r
    return r


def rutas(r: dict, clave: str = "propuestas") -> dict[str, str]:
    return {p["id"]: p["ruta"] for p in r.get(clave, [])}


# --- Ejemplos del Word ---------------------------------------------------------------

def test_word_corte_de_bobina_a_chapa(inv):
    # «Cortar una bobina B 160 2B 2x1550 para obtener chapa B 160 2B 2x1500x3000»
    r = proponer(inv, grado="ACX160", formato="chapa", acabado="2B", espesor_mm=2,
                 ancho_mm=1500, largo_mm=3000)
    p = r["propuestas"][0]
    assert p["id"] == "B-1" and p["ruta"] == "corte"
    assert p["operaciones"][0]["descripcion"] == "Cortar bobina 2x1550 a chapa 2x1500x3000"
    assert p["resultado"] == {"formato": "chapa", "acabado": "2B", "espesor_mm": 2.0, "ancho_mm": 1500.0,
                              "largo_mm": 3000.0}
    assert "CORTE" in r["reglas_aplicadas"] and "corte a chapa" in r["reglas_aplicadas"]["CORTE"]


def test_word_corte_de_bobina_a_fleje(inv):
    # «Cortar una bobina B 160 2B 2x1550 para obtener fleje B 160 2B 2x200»
    r = proponer(inv, grado="304L", formato="fleje", acabado="2B", espesor_mm=2, ancho_mm=200)
    bobina = next(p for p in r["propuestas"] if p["id"] == "B-1")
    assert bobina["ruta"] == "corte"
    assert bobina["operaciones"][0]["descripcion"] == "Cortar bobina 2x1550 a fleje 2x200"
    # La chapa B-6 (1250 de ancho) tambien vale y desperdicia menos: va antes.
    assert r["propuestas"][0]["id"] == "B-6" and r["propuestas"][0]["merma"] < bobina["merma"]


def test_word_laminacion_2b(inv):
    # «Laminar B 160 2B 4x1550 a B 160 2B 2x1550 (reducción del 50% del espesor)»
    r = proponer(inv, grado="304L", formato="bobina", acabado="2B", espesor_mm=2, ancho_mm=1550)
    assert rutas(r)["B-1"] == "exacto" and rutas(r)["B-2"] == "laminacion"
    lam = next(p for p in r["propuestas"] if p["id"] == "B-2")
    assert lam["reduccion_espesor"] == 0.5 and lam["resultado"]["acabado"] == "2B"


def test_word_laminacion_n1_a_2b(inv):
    # «Laminar B 160 N1 8x1550 a B 160 2B 3x1550 (reducción del 62.5% del espesor)»
    r = proponer(inv, grado="304L", formato="bobina", acabado="2B", espesor_mm=3, ancho_mm=1550)
    lam = next(p for p in r["propuestas"] if p["id"] == "B-3")
    assert lam["ruta"] == "laminacion" and lam["reduccion_espesor"] == 0.625
    assert lam["bulto"]["acabado"] == "No.1" and lam["resultado"]["acabado"] == "2B"
    assert "62.5%" in lam["operaciones"][0]["descripcion"]


# --- Lo imposible nunca se propone ------------------------------------------------------

def test_reduccion_menor_del_50_no(inv):
    r = proponer(inv, grado="304L", formato="bobina", acabado="2B", espesor_mm=3)   # 4 -> 3 = 25 %
    assert "B-2" not in rutas(r)


def test_reduccion_mayor_del_75_no(inv):
    r = proponer(inv, grado="304L", formato="bobina", acabado="2B", espesor_mm=1.5)  # 8 -> 1,5 = 81 %
    assert "B-3" not in rutas(r) and rutas(r).get("B-2") == "laminacion"             # 4 -> 1,5 = 62,5 % si


def test_ba_no_se_lamina(inv):
    r = proponer(inv, grado="304L", formato="bobina", acabado="BA", espesor_mm=2)
    # Sin transformacion posible no se inventa ninguna, pero se pide buscar lo mas cercano (acordado 26/11).
    assert r["propuestas"] == [] and "No inventes" in r["aviso"] and "buscar_stock" in r["aviso"]   # alternativas esta desactivada


def test_una_chapa_no_se_lamina(inv):
    r = proponer(inv, grado="304L", formato="chapa", acabado="2B", espesor_mm=2, ancho_mm=1500, largo_mm=3000)
    assert "B-5" not in rutas(r)


def test_nunca_cambia_el_grado(inv):
    r = proponer(inv, grado="316L", formato="bobina", acabado="2B", espesor_mm=2)
    assert set(rutas(r)) == {"B-7"}                       # solo el 316L, laminado 4 -> 2
    r = proponer(inv, grado="304L", formato="bobina", acabado="2B", espesor_mm=2)
    assert "B-7" not in rutas(r)


def test_nunca_agranda_medidas(inv):
    r = proponer(inv, grado="304L", formato="fleje", acabado="2B", espesor_mm=2, ancho_mm=1600)
    assert r["propuestas"] == []                          # todas las bobinas miden 1550


def test_una_bobina_se_corta_a_otra_mas_estrecha(inv):
    # Confirmado con el mentor (26/11): ademas de a chapa o a fleje, una bobina se corta a otra mas estrecha.
    r = proponer(inv, grado="304L", formato="bobina", acabado="2B", espesor_mm=2, ancho_mm=1000)
    assert rutas(r)["B-1"] == "corte"

def test_sustitucion_solo_si_no_hay_otra(inv):
    r = proponer(inv, grado="304L", formato="chapa", acabado="2B", espesor_mm=2, ancho_mm=2000, largo_mm=4000)
    assert rutas(r) == {"B-6": "sustitucion"}             # ningún bulto llega a 2000 x 4000
    assert "SUSTITUCION_DIMENSIONES" in r["reglas_aplicadas"]
    r = proponer(inv, grado="304L", formato="chapa", acabado="2B", espesor_mm=2, ancho_mm=1000, largo_mm=2000)
    assert "sustitucion" not in rutas(r).values()         # hay corte: no se ofrecen otras medidas


def test_laminar_y_despues_cortar_es_firme(inv):
    # Confirmado con el mentor (26/11): se puede laminar y despues cortar a chapa.
    r = proponer(inv, grado="304L", formato="chapa", acabado="2B", espesor_mm=1, ancho_mm=1500, largo_mm=3000)
    assert set(rutas(r).values()) == {"laminacion+corte"} and "pendientes_de_confirmar" not in r
    assert all([op["regla"] for op in p["operaciones"]] == ["LAMINACION", "CORTE"] for p in r["propuestas"])

def test_cantidad_que_ningun_bulto_cubre(inv):
    r = proponer(inv, grado="304L", formato="chapa", acabado="2B", espesor_mm=2, ancho_mm=1000, largo_mm=2000,
                 cantidad_kg=50000)
    assert "Ni sumando todos" in r["aviso"] and "combinacion" not in r


def test_faltan_datos_obligatorios(inv):
    r, error = herramientas.ejecutar(inv, "proponer_transformaciones", {"grado": "304L", "formato": "chapa",
                                                                        "espesor_mm": None})
    assert error and "espesor_mm" in r["error"]


# --- Límites exactos de la «línea roja» (issue) ------------------------------------------

@pytest.mark.parametrize("espesor, laminable", [
    (2.04, False),   # 4 -> 2,04 = 49 %: no llega al mínimo
    (2.00, True),    # 50 %: justo en el límite
    (1.00, True),    # 75 %: justo en el límite
    (0.96, False),   # 76 %: pasa del máximo
])
def test_limites_exactos_de_la_laminacion(inv, espesor, laminable):
    r = proponer(inv, grado="304L", formato="bobina", acabado="2B", espesor_mm=espesor)
    assert (rutas(r).get("B-2") == "laminacion") is laminable


# --- Cantidad: porcentaje cubierto y combinación de bultos ------------------------------

def test_combinacion_con_los_menos_bultos_posibles(inv):
    # Chapa 2 x 1000 x 2000, 12 t: ningun bulto llega solo (el mayor, B-3, 9.500 kg); dos juntos si.
    r = proponer(inv, grado="304L", formato="chapa", acabado="2B", espesor_mm=2, ancho_mm=1000, largo_mm=2000,
                 cantidad_kg=12000)
    combinacion = r["combinacion"]
    assert len(combinacion["bultos"]) == 2 and combinacion["kg_total"] >= 12000

def test_sin_combinacion_si_un_bulto_basta(inv):
    r = proponer(inv, grado="304L", formato="chapa", acabado="2B", espesor_mm=2, ancho_mm=1000, largo_mm=2000,
                 cantidad_kg=5000)
    assert "combinacion" not in r and r["propuestas"][0]["id"] == "B-1"


# --- Orden dentro de cada nivel ---------------------------------------------------------

def test_a_igual_merma_menor_reduccion_al_laminar(inv):
    # 4 -> 2 (50 %) va antes que 8 -> 2 (75 %): mismo resultado, menos esfuerzo de laminación.
    r = proponer(inv, grado="304L", formato="bobina", acabado="2B", espesor_mm=2, ancho_mm=1550)
    laminaciones = [p["id"] for p in r["propuestas"] if p["ruta"] == "laminacion"]
    assert laminaciones == ["B-2", "B-3"]


def test_a_igualdad_el_peso_mas_cercano_a_lo_pedido():
    from conftest import excel as excel_prueba
    # B-1 (1.200 kg) y B-2 (900 kg): dos chapas exactas
    inv = InventarioReto(contenido=excel_prueba(), lista_fichas=fichas_prueba())
    pedido = dict(grado="304L", formato="chapa", acabado="2B", espesor_mm=2, ancho_mm=1500, largo_mm=3000)
    assert proponer(inv, **pedido, cantidad_kg=900)["propuestas"][0]["id"] == "B-2"
    assert proponer(inv, **pedido, cantidad_kg=1200)["propuestas"][0]["id"] == "B-1"


# --- Aviso de plazo de producción -------------------------------------------------------

def test_las_transformaciones_avisan_de_plazo_y_confirmacion(inv):
    r = proponer(inv, grado="304L", formato="fleje", acabado="2B", espesor_mm=2, ancho_mm=200)
    assert "plazo de producción" in r["aviso_produccion"]
    r = proponer(inv, grado="316L", formato="bobina", acabado="2B", espesor_mm=4, ancho_mm=1550)   # exacto
    assert "aviso_produccion" not in r
