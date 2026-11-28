"""Tests de la busqueda vectorial del catalogo, sin red: el embedder es falso y determinista."""

import hashlib
import re

import numpy as np
import pytest

from asistente import herramientas
from asistente.datos import ErrorDatos
from asistente.vectores import BuscadorCatalogo, IndiceCatalogo, trocear_ficha

DIM = 256


def embedder_falso(textos):
    """Bolsa de palabras con hash: textos con palabras en comun quedan cerca. Sin red."""
    matriz = np.zeros((len(textos), DIM), dtype=np.float32)
    for i, texto in enumerate(textos):
        for palabra in re.findall(r"\w{3,}", texto.lower()):
            matriz[i, int(hashlib.md5(palabra.encode()).hexdigest(), 16) % DIM] += 1
    matriz += 1e-6
    return matriz / np.linalg.norm(matriz, axis=1, keepdims=True)


FICHA_441 = """1/2 ACERO INOXIDABLE FERRÍTICO ACX 845 DESIGNACIÓN EN DESIGNACIÓN ASTM 1.4509 S43940
DESCRIPCIÓN El ACX 845 es un acero ferrítico estabilizado con titanio y niobio.
COMPOSICIÓN QUÍMICA C Si Mn ≤0,03 ≤1,00
APLICACIONES - Sistemas de escape de automoción - Quemadores domésticos - Mobiliario de hostelería
SOLDADURA No se recomienda para soldar sin precauciones.
OXIDACIÓN EN CALIENTE Resiste la oxidación hasta 850 ºC."""

FICHA_301 = """ACERO INOXIDABLE AUSTENÍTICO AL 7% DE NÍQUEL ACX 100 DESIGNACIÓN 1.4310
DESCRIPCIÓN Austenítico que endurece mucho en frío.
APLICACIONES - Elementos decorativos arquitectónicos - Cubertería y menaje - Muelles"""

META_441 = {"acx": "ACX845", "en": "1.4509", "familia": "ferrítico", "fichero": "Ferríticos/441.pdf"}
META_301 = {"acx": "ACX100", "en": "1.4310", "familia": "austenítico", "fichero": "Austeníticos/301.pdf"}


def trozos():
    return trocear_ficha(FICHA_441, META_441, "441") + trocear_ficha(FICHA_301, META_301, "301")


def test_trocear_por_secciones_y_una_aplicacion_por_trozo():
    t = trocear_ficha(FICHA_441, META_441, "441")
    secciones = [x["seccion"] for x in t]
    assert "APLICACIONES" in secciones and "OXIDACIÓN EN CALIENTE" in secciones and "DESCRIPCIÓN" in secciones
    # Fuera: tablas de cifras y SOLDADURA (puede decir «no se recomienda para soldar»)
    assert not {"DESIGNACIÓN", "COMPOSICIÓN QUÍMICA", "SOLDADURA"} & set(secciones)
    aplicaciones = [x["texto"] for x in t if x["seccion"] == "APLICACIONES"]
    assert any(a.endswith("Quemadores domésticos") for a in aplicaciones)   # una por trozo
    # Cada trozo se identifica solo: grado, ACX y Euronorma en la cabecera
    assert all("ACX845" in x["texto"] and "441" in x["texto"] and "1.4509" in x["texto"] for x in t)


def test_buscar_agrupa_por_grado_y_trae_evidencia():
    indice = IndiceCatalogo.construir(trozos(), embedder_falso)
    r = BuscadorCatalogo(indice, embedder_falso).buscar("para hacer muelles", k=2)
    assert [g["grado"] for g in r][0] == "301"
    assert len({g["en"] for g in r}) == len(r)                    # un resultado por grado
    assert "Muelles" in r[0]["evidencias"][0]["texto"] and r[0]["acx"] == ["ACX100"]


def test_guardar_y_cargar(tmp_path):
    indice = IndiceCatalogo.construir(trozos(), embedder_falso, modelo="falso")
    indice.guardar(tmp_path)
    cargado = IndiceCatalogo.cargar(tmp_path)
    assert cargado.trozos == indice.trozos and np.allclose(cargado.matriz, indice.matriz)
    assert cargado.modelo == "falso"


def test_sin_indice_el_error_dice_como_generarlo(tmp_path):
    with pytest.raises(ErrorDatos, match="asistente.vectorizar"):
        IndiceCatalogo.cargar(tmp_path)


# --- Herramienta buscar_catalogo ----------------------------------------------------

@pytest.fixture
def inv_con_catalogo(inv):
    inv.poner_buscador(BuscadorCatalogo(IndiceCatalogo.construir(trozos(), embedder_falso), embedder_falso))
    return inv


def test_buscar_catalogo_junta_diccionario_codigos_y_usos(inv_con_catalogo):
    r, error = herramientas.ejecutar(inv_con_catalogo, "buscar_catalogo",
                                     {"consulta": "fleje brillante para el escape de un coche, 441 o 999"})
    assert not error
    assert ("brillante", ["BA", "SBA"]) in [(t["expresion"], t["valores"]) for t in r["terminos"]]
    assert r["grados_citados"][0]["grados"] == ["441"]
    assert r["codigos_desconocidos"] == ["999"] and "no existe" in r["aviso_codigos"]
    primero = r["candidatos_por_uso"][0]
    assert primero["grado"] == "441" and "escape" in primero["evidencias"][0]["texto"].lower()
    assert primero["en_stock"] == {"bultos": 1, "kg": 1556}      # el fleje 441 del Excel de prueba


def test_cantidades_no_se_confunden_con_aceros(inv_con_catalogo):
    r, _ = herramientas.ejecutar(inv_con_catalogo, "buscar_catalogo", {"consulta": "100 kg de chapa de 150 mm"})
    assert "codigos_desconocidos" not in r and r["grados_citados"] == []


def test_sin_indice_sigue_funcionando_con_el_diccionario(inv):
    r, error = herramientas.ejecutar(inv, "buscar_catalogo", {"consulta": "rollo satinado"})
    assert not error and r["terminos"] and "vectorizar" in r["aviso_catalogo"]


def test_buscar_stock_acepta_varios_acabados(inv):
    r, _ = herramientas.ejecutar(inv, "buscar_stock", {"grado": "430", "acabado": "BA, SBA"})
    assert r["interpretado"]["acabados"] == ["BA", "SBA"] and r["productos"]


def test_candidato_sin_stock_muestra_stock_del_mismo_aisi(monkeypatch):
    """316L: 1.4432 (ACX260) sin stock, pero 1.4404 (ACX240) si: el modelo no debe decir «no hay 316L»."""
    from asistente.datos_reto import InventarioReto
    from asistente.fichas import metadatos_desde_nombre
    from tests.conftest import FICHAS, excel

    monkeypatch.setattr("asistente.fichas.texto_ficha", lambda ruta: "x")
    nombres = FICHAS + ["Austeníticos/Inoxidable_austenitico_1.4432_AISI_316L_ASTM_S31603_ACX260.pdf"]
    fichas = [metadatos_desde_nombre(n) | {"ruta": f"/no/existe/{n}"} for n in nombres]
    inv = InventarioReto(contenido=excel(), lista_fichas=fichas)
    candidatos = [
        {"grado": "316L", "en": "1.4432", "acx": ["ACX260"], "evidencias": []},
        {"grado": "441", "en": "1.4509", "acx": ["ACX845"], "evidencias": []},
    ]
    monkeypatch.setattr(inv, "buscar_catalogo", lambda consulta, k=3: candidatos)
    r, error = herramientas.ejecutar(inv, "buscar_catalogo", {"consulta": "agua de mar"})
    assert not error
    sin_stock, con_stock = r["candidatos_por_uso"]
    assert sin_stock["en_stock"] == {"bultos": 0, "kg": 0}
    assert sin_stock["stock_mismo_aisi"] == [
        {"en": "1.4404", "acx": ["ACX240"], "aisi": "316L", "bultos": 3, "kg": 10315}]
    assert "stock_mismo_aisi" not in con_stock          # con stock propio y sin hermanas: sin cambios
    assert con_stock["en_stock"] == {"bultos": 1, "kg": 1556}
