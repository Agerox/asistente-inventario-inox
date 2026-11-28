"""Tests del diccionario coloquial -> tecnico (data/diccionario.yaml)."""

import re
from pathlib import Path

import pytest
import yaml

from asistente import diccionario, dominio

BANCO = yaml.safe_load((Path(__file__).resolve().parent.parent / "eval" / "peticiones_coloquiales.yaml")
                       .read_text(encoding="utf-8"))["peticiones"]
# Formatos de chapa que existen en el inventario real (ancho x largo)
FORMATOS_CHAPA_INVENTARIO = {"1000 x 2000", "1250 x 2500", "1500 x 3000", "1250 x 3000", "914 x 2438"}
OPERACIONES_DEL_WORD = {"corte", "laminación", "sustitución de dimensiones"}


def _valores(tipo: str) -> set[str]:
    return {v for e in diccionario.cargar() if e.tipo == tipo for v in e.valores}


# --- Todo valor existe en el sistema (no se inventa nada) --------------------------------

def test_los_acabados_y_temples_existen_en_el_dominio():
    canonicos = {dominio.normalizar_acabado(a) for a in dominio.acabados_validos()}
    assert _valores("acabado") <= canonicos
    assert _valores("temple") <= set(dominio.TEMPLES)


def test_los_formatos_existen():
    assert _valores("formato") <= set(dominio.FORMATOS)
    assert _valores("medida_chapa") <= FORMATOS_CHAPA_INVENTARIO


def test_las_operaciones_son_las_del_word():
    assert _valores("operacion") == OPERACIONES_DEL_WORD


def test_los_grados_familias_y_propiedades_existen_en_el_catalogo(inv):
    for tipo in diccionario.TIPOS_GRADO:
        faltan = [g for g in _valores(tipo) if not inv.catalogo().resolver(g)]
        # En la prueba solo hay 9 fichas: se comprueba contra la lista real de nombres del catalogo
        faltan = [g for g in faltan if g not in NOMBRES_CATALOGO_REAL]
        assert not faltan, f"{tipo}: {faltan} no existen"


# Los 36 grados del catalogo real (nombres habituales), por si la prueba no tiene su ficha
NOMBRES_CATALOGO_REAL = {"1.4513", "1.4526", "2001", "201", "2101", "2205", "2304", "301", "301LN", "304", "304L",
                         "309", "309S", "310S", "314", "316", "316L", "316Ti", "321", "409L", "420", "420MoV",
                         "430", "430Nb", "430Ti", "434", "441", "444", "904L"}


def test_lo_no_disponible_y_sin_datos_no_tiene_valores():
    assert not _valores("no_disponible") and not _valores("sin_datos")


def test_cada_entrada_lleva_fuente_y_nota():
    assert all(e.fuente and e.nota for e in diccionario.cargar())


def test_no_hay_expresiones_repetidas():
    vistas: dict[str, str] = {}
    for e in diccionario.cargar():
        assert vistas.setdefault(e.expresion, e.tipo + str(e.valores)) == e.tipo + str(e.valores), \
            f"«{e.expresion}» aparece con dos significados"


def test_tamano_del_diccionario():
    assert len(diccionario.cargar()) >= 400


# --- Interpretacion --------------------------------------------------------------------

@pytest.mark.parametrize("caso", BANCO, ids=[c["frase"][:40] for c in BANCO])
def test_banco_de_peticiones_coloquiales(caso):
    encontrados = [(t["expresion"], t["valores"]) for t in diccionario.interpretar(caso["frase"])]
    for expresion, valores in caso["reconoce"]:
        expresion = diccionario._normal(expresion)   # el banco se escribe como habla la gente
        assert (expresion, valores) in encontrados, f"no reconoce «{expresion}» en «{caso['frase']}»: {encontrados}"


def test_la_expresion_mas_larga_gana_y_no_se_solapa():
    terminos = diccionario.interpretar("chapa super brillante")
    assert [t["expresion"] for t in terminos] == ["chapa", "super brillante"]
    # «herramientas de corte» es un uso, no la operacion de corte
    assert [t["tipo"] for t in diccionario.interpretar("herramientas de corte")] == ["propiedad"]


def test_palabras_completas_y_sin_tildes():
    assert diccionario.interpretar("BRILLANTÍSIMO") == []        # no es «brillante»
    assert [t["valores"] for t in diccionario.interpretar("Acabado Mate")] == [["2B", "2D"]]


@pytest.mark.parametrize("frase, mm", [
    ("ocho décimas", "0,8 mm"), ("8 decimas", "0,8 mm"), ("cinco décimas", "0,5 mm"), ("doce decimas", "1,2 mm"),
    ("milímetro y medio", "1,5 mm"), ("2 mm y medio", "2,5 mm"), ("medio milímetro", "0,5 mm"),
    ("tres milímetros", "3 mm"),
])
def test_medidas_habladas(frase, mm):
    medidas = [t for t in diccionario.interpretar(frase) if t["tipo"] == "medida"]
    assert [m["valores"] for m in medidas] == [[mm]]


def test_decimas_como_medida_no_duplica_la_unidad():
    tipos = [t["tipo"] for t in diccionario.interpretar("ocho décimas")]
    assert tipos == ["medida"]


def test_espejo_no_se_traduce_a_otro_acabado():
    assert {t["tipo"] for t in diccionario.interpretar("acabado espejo")} == {"no_disponible"}


def test_las_expresiones_estan_normalizadas_en_el_yaml():
    # Sin mayusculas ni tildes: si no, nunca coincidirian.
    assert all(e.expresion == e.expresion.lower() and not re.search(r"[áéíóúñü]", e.expresion)
               for e in diccionario.cargar())
