"""Tests de la interfaz. No llaman a ningun LLM: la app recibe un asistente con el modelo guionizado.

Uso:  python -m pytest
"""

from pathlib import Path

from conftest import excel, fichas_prueba
from streamlit.testing.v1 import AppTest

from asistente.agente import Asistente
from asistente.datos_reto import InventarioReto
from asistente.proveedor import ErrorProveedor
from test_asistente import (PROPONER_316L_CORTE, BUSCAR_316L_BA, CHAPA_316L_2B, INVENTADO, ModeloGuionizado,
                            dice, pide)

APP = str(Path(__file__).resolve().parent.parent / "app.py")
EJEMPLO_BRILLANTE = "ejemplo_0"


class ModeloSinClave:
    """Proveedor falso que falla como el real cuando no hay clave de API."""

    def completar(self, sistema, mensajes, herramientas):
        raise ErrorProveedor("Clave de API no válida. Revisa ANTHROPIC_FOUNDRY_API_KEY en .env.")


def inventario() -> InventarioReto:
    return InventarioReto(contenido=excel(), lista_fichas=fichas_prueba())


def abrir(modelo) -> AppTest:
    app = AppTest.from_file(APP, default_timeout=30)
    app.session_state["asistente"] = Asistente(modelo, inventario())
    return app.run()


def guion_brillante(*mas):
    return ModeloGuionizado(
        pide("buscar_stock", **BUSCAR_316L_BA),
        pide("proponer_transformaciones", **PROPONER_316L_CORTE),
        dice(f"No hay 316L de 2 mm en 900 x 1500. Se puede cortar {CHAPA_316L_2B} (1000 x 2000)."),
        *mas)


def textos(elementos) -> str:
    return "\n".join(e.value for e in elementos)


def test_arranca_sin_excepciones_y_sin_mensajes():
    app = abrir(ModeloGuionizado())
    assert not app.exception and not app.error
    assert len(app.chat_message) == 0 and len(app.dataframe) == 0
    assert len([b for b in app.button if b.key.startswith("ejemplo_")]) >= 5


def test_un_ejemplo_produce_respuesta_con_traza_tabla_y_verificador():
    app = abrir(guion_brillante())
    app.button(key=EJEMPLO_BRILLANTE).click().run()
    assert not app.exception and not app.error

    # Chat: la pregunta del ejemplo y la respuesta
    assert [m.name for m in app.chat_message] == ["user", "assistant"]
    assert "ocho décimas" in app.chat_message[0].markdown[0].value
    assert CHAPA_316L_2B in app.chat_message[1].markdown[0].value

    # Tabla: sale de Respuesta.productos (los datos reales), no del texto
    tabla = app.dataframe[0].value
    assert list(tabla["Bulto"]) == [CHAPA_316L_2B] and tabla["Acabado"][0] == "2B"
    assert tabla["Peso (kg)"][0] == 1215

    # Traza: los dos pasos, con sus filtros, y el detalle de la alternativa junto al bulto
    panel = textos(app.markdown)
    assert "`buscar_stock`" in panel and "`proponer_transformaciones`" in panel
    assert "grado: **316L**" in panel and "acabado: **BA**" in panel
    assert "0 productos con stock" in panel
    assert "1 corte" in panel
    assert "Transformación (corte): Cortar chapa 2x1000x2000 a chapa 2x900x1500 [CORTE]" in panel

    # Verificador y metricas
    assert "Respuesta verificada" in app.success[0].value and CHAPA_316L_2B in app.success[0].value
    assert "3 llamadas al modelo" in textos(app.caption)


def test_una_segunda_pregunta_conserva_el_historial():
    app = abrir(guion_brillante(dice(f"Sí, {CHAPA_316L_2B} pesa 1215 kg.")))
    app.button(key=EJEMPLO_BRILLANTE).click().run()
    app.chat_input[0].set_value("¿Cuánto pesa?").run()
    assert not app.exception and not app.error

    assert [m.name for m in app.chat_message] == ["user", "assistant", "user", "assistant"]
    assert CHAPA_316L_2B in app.chat_message[3].markdown[0].value
    # El panel enseña la ultima respuesta; el detalle del bulto viene de la busqueda del turno anterior
    assert list(app.dataframe[0].value["Bulto"]) == [CHAPA_316L_2B]
    assert "Transformación (corte)" in textos(app.markdown)
    assert len(app.session_state["conversacion"].mensajes) == 8


def test_texto_sustituido_se_avisa():
    modelo = ModeloGuionizado(pide("proponer_transformaciones", **PROPONER_316L_CORTE),
                              dice(f"Te recomiendo {INVENTADO}."), dice(f"Insisto: {INVENTADO}."))
    app = abrir(modelo)
    app.chat_input[0].set_value("Chapa 316L BA de 2 mm").run()
    assert not app.exception
    assert "Texto sustituido" in app.warning[0].value
    assert INVENTADO not in app.chat_message[1].markdown[0].value


def test_error_de_herramienta_se_ve_en_la_traza():
    app = abrir(ModeloGuionizado(pide("buscar_stock", grado="317"), dice("No reconozco ese grado.")))
    app.chat_input[0].set_value("Chapa 317").run()
    assert not app.exception and not app.error
    assert "Grado no reconocido" in app.warning[0].value


def test_error_del_proveedor_se_muestra_y_la_app_sigue_viva():
    app = abrir(ModeloSinClave())
    app.chat_input[0].set_value("Chapa 304").run()
    assert not app.exception
    assert "ANTHROPIC_FOUNDRY_API_KEY" in app.error[0].value
    # La pregunta fallida no se queda en la conversacion que se envia al modelo
    assert app.session_state["conversacion"].mensajes == []

    # La app sigue viva: con un proveedor que funciona, la siguiente pregunta se responde
    app.session_state["asistente"] = Asistente(ModeloGuionizado(dice("¿Qué espesor necesitas?")), inventario())
    app.chat_input[0].set_value("Necesito acero").run()
    assert not app.exception
    assert app.chat_message[-1].markdown[0].value == "¿Qué espesor necesitas?"


def test_nueva_conversacion_vacia_el_chat():
    app = abrir(guion_brillante())
    app.button(key=EJEMPLO_BRILLANTE).click().run()
    app.button(key="nueva").click().run()
    assert not app.exception
    assert len(app.chat_message) == 0 and len(app.dataframe) == 0
    assert app.session_state["conversacion"].mensajes == []
