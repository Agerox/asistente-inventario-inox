"""Transparencia y documentacion: se avisa de que responde una IA y el README describe lo que hay.

Uso:  python -m pytest
"""

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
AVISO = "Responde un asistente de inteligencia artificial: puede equivocarse."


def leer(ruta: str) -> str:
    return (RAIZ / ruta).read_text(encoding="utf-8")


def test_la_web_avisa_de_que_responde_una_ia():
    assert AVISO in leer("servidor/static/index.html")


def test_el_aviso_se_ve_siempre_no_solo_con_el_chat_vacio():
    html = leer("servidor/static/index.html")
    # Va despues de la caja de texto, fuera de la bienvenida (que se oculta al empezar a hablar) y sin ocultarse.
    etiqueta = re.search(r'<p[^>]*id="aviso-ia"[^>]*>', html)
    assert etiqueta and "hidden" not in etiqueta[0]
    assert html.index('id="form-pregunta"') < etiqueta.start() < html.index('id="panel-razonamiento"')


def test_streamlit_tambien_avisa():
    assert AVISO in leer("app.py")


def test_el_readme_describe_el_producto_actual():
    readme = leer("README.md")
    for viejo in ("sintétic", "generar_datos", "ACX-\\d", "rotación, prioridad", "prioridad_comercial", "stock parado"):
        assert viejo not in readme, viejo
    for actual in ("proponer_transformaciones", "DATOS_ORIGEN", "inteligencia artificial", "2.411"):
        assert actual in readme, actual


def test_el_readme_no_lleva_claves():
    readme = leer("README.md")
    assert not re.search(r"dapi[0-9a-f]{20,}|(API_KEY|TOKEN)=\S{12,}", readme)
    assert 'clave "comercial"' not in readme


def test_la_pantalla_no_promete_stock_en_tiempo_real():
    # El inventario se lee al arrancar: la pantalla solo puede decir lo que se cumple.
    html = leer("servidor/static/index.html")
    assert "tiempo real" not in html and "Comprobado contra el inventario" in html
