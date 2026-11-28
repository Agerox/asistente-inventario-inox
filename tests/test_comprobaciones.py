"""Tests de comprobaciones que fallaban por error nuestro, no del modelo:
  1. Un id que no existe (B-0039) tiene que contar como inventado, y un id no se corta en dos.
  2. Una pregunta de aclaracion sin signo de interrogacion tiene que contar como pregunta.

Uso:  python -m pytest tests/test_comprobaciones.py
"""

from asistente import validador
from eval import evaluar


def test_id_inexistente_se_detecta_y_cuenta_como_inventado(inv):
    texto = "Te recomiendo B-0039, con 69.160 kg."
    assert validador.ids_en_texto(texto) == ["B-0039"]
    v = validador.validar(texto, set(), inv)
    assert v.inventados == ["B-0039"]
    assert not v.ok


def test_un_id_largo_sigue_siendo_uno_solo():
    # Con limites de palabra, un id de cuatro digitos no se corta en dos ni se confunde con kilos.
    assert validador.ids_en_texto("Bulto B-2371, 1.200 kg.") == ["B-2371"]


def test_pide_aclaracion_con_interrogacion_en_cualquier_linea():
    assert evaluar.pide_aclaracion("Para afinar la búsqueda:\n¿Qué grado o para qué aplicación lo necesita?")


def test_pide_aclaracion_sin_interrogacion_pero_pidiendo_datos():
    # El texto real que el modelo dio en amb-01: pide datos en una frase y cierra sin "?".
    texto = ("Para poder ayudarte, necesito que me proporciones más detalles sobre el pedido. "
             "Por favor, indícame el grado de acero, el formato y la cantidad necesaria.")
    assert evaluar.pide_aclaracion(texto)


def test_una_recomendacion_no_cuenta_como_aclaracion():
    assert not evaluar.pide_aclaracion("Te recomiendo B-2371, chapa 304L 2B, con 1.200 kg.")
