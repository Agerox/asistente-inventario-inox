"""Tests del backend. No llaman a ningun LLM: el modelo se sustituye por uno guionizado.

El inventario es el Excel minimo de conftest.py, con el formato real de Acerinox.
Uso:  python -m pytest
"""

import sqlite3

import pytest

from asistente import agente, dominio, herramientas, roles
from asistente.agente import Asistente, Conversacion
from asistente.proveedor import Llamada, RespuestaLLM
from asistente.validador import ids_en_resultado, validar

# Bultos del Excel de prueba (ver FILAS en conftest.py)
CHAPA_304L_A, CHAPA_304L_B = "B-1", "B-2"
CHAPA_316L_2B = "B-3"
BOBINA_430_BA = "B-5"
FLEJE_430_BA = "B-6"
FLEJE_441 = "B-7"
INVENTADO = "B-99999"


class ModeloGuionizado:
    """Proveedor falso: devuelve las respuestas del guion, una por llamada."""

    def __init__(self, *guion: RespuestaLLM):
        self._guion = list(guion)
        self.mensajes_recibidos = []

    def completar(self, sistema, mensajes, herramientas):
        self.mensajes_recibidos.append(list(mensajes))
        return self._guion.pop(0)


def pide(nombre, **argumentos) -> RespuestaLLM:
    return RespuestaLLM(texto="", llamadas=[Llamada("t1", nombre, argumentos)], fin="herramientas")


def dice(texto) -> RespuestaLLM:
    return RespuestaLLM(texto=texto)


BUSCAR_316L_BA = dict(grado="316L", formato="chapa", acabado="BA", espesor_min=2, espesor_max=2)
# Chapa 316L 2B de 2 mm en 900 x 1500: no hay exacta, sale cortando B-3 (1000 x 2000).
PROPONER_316L_CORTE = dict(grado="316L", formato="chapa", acabado="2B", espesor_mm=2, ancho_mm=900, largo_mm=1500)
BUSCAR_304L = dict(grado="304L", formato="chapa", acabado="2B", espesor_min=2, espesor_max=2)


# --- Catalogo de grados (dominio) ---------------------------------------------------

@pytest.mark.parametrize("texto, euronormas", [
    ("316L", {"1.4404"}), ("aisi 316l", {"1.4404"}), ("1.4404", {"1.4404"}), ("S31603", {"1.4404"}),
    ("ACX240", {"1.4404"}), ("EN 1.4301", {"1.4301"}), ("AISI-304", {"1.4301"}), ("304L", {"1.4307"}),
    ("441", {"1.4509"}), ("ACX845", {"1.4509"}), ("dúplex 2205", {"1.4462"}), ("2001", {"1.4482"}),
    ("409L", {"1.4512"}), ("acero inox 430", {"1.4016"}), ("304L/304", {"1.4301", "1.4307"}),
    ("317", set()), ("acero 999", set()), ("304/999", set()),
])
def test_resolver_grado(inv, texto, euronormas):
    assert inv.catalogo().resolver(texto) == euronormas


def test_el_catalogo_sale_de_fichas_e_inventario(inv):
    cat = inv.catalogo()
    assert cat.grado("1.4509").nombre == "441"        # 441 lo aporta el inventario; la ficha no trae AISI
    assert cat.grado("1.4462").nombre == "2205"       # nombre del duplex, de la ficha
    assert cat.grado("1.4301").acx == {"ACX120"}
    assert cat.grado("1.4310").familia is None        # 301 sin ficha en la prueba: no se inventa la familia
    assert "1.4401" in {g.en for g in cat}            # 316 esta en el catalogo aunque no tenga stock


@pytest.mark.parametrize("texto, esperado", [
    ("NR.1", "No.1"), ("N1", "No.1"), ("2b", "2B"), ("SCOTCH BRT", "Scotch Brite"),
    ("2K / Scotch Brite", "Scotch Brite"), ("N4-G-320", "No.4 G320"), ("HL (240)", "HL 240"), ("rugoso", None),
])
def test_normalizar_acabado(texto, esperado):
    assert dominio.normalizar_acabado(texto) == esperado


def test_familia_de_acabado_y_temple():
    assert dominio.expandir_acabado("N4") == ["No.4 G180", "No.4 G240", "No.4 G320", "No.4 G400"]
    assert dominio.acabado_y_temple("1/4 HT") == (None, "1/4 HT")
    assert dominio.acabado_y_temple("10") == ("10", None)   # lo desconocido se conserva, no se inventa


@pytest.mark.parametrize("texto, esperado", [("Sheets", "chapa"), ("coil", "bobina"), ("strip", "fleje"),
                                             ("barra", None)])
def test_normalizar_formato(texto, esperado):
    assert dominio.normalizar_formato(texto) == esperado


def test_formato_deducido_de_las_medidas():
    assert dominio.formato_de_bulto(3000, 1500) == "chapa"
    assert dominio.formato_de_bulto(None, 1250) == "bobina"
    assert dominio.formato_de_bulto(None, 110) == "fleje"


# --- Inventario real ---------------------------------------------------------------

def test_el_excel_se_traduce_al_esquema_interno(inv):
    b = {p["id"]: p for p in inv.por_ids(["B-1", "B-6", "B-8", "B-9", "B-11", "B-13"])}
    assert b["B-1"]["formato"] == "chapa" and b["B-1"]["ancho_mm"] == 1500 and b["B-1"]["largo_mm"] == 3000
    assert b["B-6"]["formato"] == "fleje"
    assert b["B-8"]["acabado"] == "No.1" and b["B-8"]["acabado_original"] == "NR.1"
    assert b["B-9"]["acabado"] is None and b["B-9"]["temple"] == "1/4 HT"
    assert b["B-11"]["grado"] == "1.4482"
    assert b["B-13"]["acabado"] == "Scotch Brite"
    assert b["B-1"]["stock_kg"] == 1200   # el stock de un bulto es su peso


def test_inventario_es_de_solo_lectura(inv):
    with pytest.raises(sqlite3.OperationalError):
        inv._con.execute("DELETE FROM inventario")


# --- Herramientas ------------------------------------------------------------------

def test_buscar_sin_stock_avisa(inv):
    r, error = herramientas.ejecutar(inv, "buscar_stock", BUSCAR_316L_BA)
    assert not error and r["productos"] == [] and "proponer_transformaciones" in r["aviso"]


def test_buscar_por_cualquier_designacion(inv):
    for grado in ("316L", "1.4404", "ACX240", "S31603"):
        r, _ = herramientas.ejecutar(inv, "buscar_stock", {"grado": grado, "formato": "sheet"})
        assert [p["id"] for p in r["productos"]] == ["B-3", "B-12"]


def test_un_grado_doble_aparece_buscando_cualquiera_de_los_dos(inv):
    for grado in ("304", "304L"):
        r, _ = herramientas.ejecutar(inv, "buscar_stock", {"grado": grado, "formato": "chapa", "acabado": "2B"})
        assert {CHAPA_304L_A, CHAPA_304L_B} <= {p["id"] for p in r["productos"]}


def test_el_441_existe(inv):
    r, _ = herramientas.ejecutar(inv, "buscar_stock", {"grado": "441", "formato": "fleje", "espesor_min": 0.8,
                                                       "espesor_max": 0.8})
    assert [p["id"] for p in r["productos"]] == [FLEJE_441]


def test_buscar_stock_combina_bultos_para_la_cantidad(inv):
    # B-1 (1.200 kg) y B-2 (900 kg): ninguno llega a 2 t solo; juntos sí.
    r, _ = herramientas.ejecutar(inv, "buscar_stock", {**BUSCAR_304L, "cantidad_kg": 2000})
    assert [b["id"] for b in r["combinacion"]["bultos"]] == [CHAPA_304L_A, CHAPA_304L_B]
    assert r["combinacion"]["kg_total"] == 2100
    r, _ = herramientas.ejecutar(inv, "buscar_stock", {**BUSCAR_304L, "cantidad_kg": 5000})
    assert "combinacion" not in r and "no llega" in r["aviso_cantidad"]
    r, _ = herramientas.ejecutar(inv, "buscar_stock", {**BUSCAR_304L, "cantidad_kg": 1000})
    assert "combinacion" not in r and "aviso_cantidad" not in r       # B-1 basta


def test_filtro_de_temple(inv):
    r, _ = herramientas.ejecutar(inv, "buscar_stock", {"grado": "301", "temple": "1/4 HT"})
    assert [p["id"] for p in r["productos"]] == ["B-9"] and r["productos"][0]["temple"] == "1/4 HT"
    r, error = herramientas.ejecutar(inv, "buscar_stock", {"grado": "301", "acabado": "1/4 HT"})
    assert error and "temple" in r["error"]


def test_largo_minimo_solo_filtra_chapas(inv):
    r, _ = herramientas.ejecutar(inv, "buscar_stock", {"grado": "316L", "largo_min": 2500})
    ids = {p["id"] for p in r["productos"]}
    assert "B-4" in ids and "B-3" not in ids   # la bobina no tiene largo; la chapa de 2000 no llega


def test_ajuste_penaliza_corte_y_bulto_insuficiente(inv):
    r, _ = herramientas.ejecutar(inv, "buscar_stock", dict(
        grado="430", formato="bobina", acabado="BA", ancho_min=900, cantidad_kg=10000))
    p = r["productos"][0]
    assert p["id"] == BOBINA_430_BA and p["ajuste"] < 100
    assert any("corte" in n for n in p["notas"]) and any("cubre" in n for n in p["notas"])


def test_a_igual_ajuste_menos_desperdicio_primero(inv):
    r, _ = herramientas.ejecutar(inv, "buscar_stock", {"grado": "430", "acabado": "BA", "ancho_min": 100})
    assert r["productos"][0]["id"] == FLEJE_430_BA   # 110 mm sobra menos que 1000 mm


def test_filtros_aplicados_se_pueden_reutilizar(inv):
    r, _ = herramientas.ejecutar(inv, "buscar_stock", {**BUSCAR_304L, "acabado": "N4"})
    assert r["interpretado"]["acabados"][0] == "No.4 G180"
    otra, error = herramientas.ejecutar(inv, "buscar_stock", r["filtros_aplicados"])
    assert not error and otra["filtros_aplicados"] == r["filtros_aplicados"]


def test_ficha_tecnica_real(inv):
    r, error = herramientas.ejecutar(inv, "ficha_tecnica", {"grado": "441"})
    assert not error and r["fichas"][0]["acx"] == "ACX845" and "escape" in r["fichas"][0]["texto"]
    r, _ = herramientas.ejecutar(inv, "ficha_tecnica", {"grado": "301"})
    assert "fichas" not in r and "No hay ficha" in r["aviso"]


def test_alternativas_desactivadas_hasta_que_las_aprueben(inv):
    # «Otro espesor / otro acabado» no está en el Word: la herramienta no se ofrece al modelo.
    assert "alternativas" not in {h["nombre"] for h in herramientas.esquemas()}
    r, error = herramientas.ejecutar(inv, "alternativas", {"grado": "316L", "formato": "chapa"})
    assert error and "No existe" in r["error"]


def test_alternativas_nunca_cambian_el_grado(inv):
    # El código se conserva por si los mentores lo aprueban: sigue sin cambiar nunca el grado.
    r = herramientas.alternativas(inv, grado="316L", formato="chapa", acabado="BA", espesor_mm=2)
    # B-12 (316L 2B de 1,5 mm) cambia espesor Y acabado a la vez: una alternativa solo cambia una cosa.
    assert {a["id"]: a["tipo"] for a in r["alternativas"]} == {CHAPA_316L_2B: "otro_acabado"}
    assert all(a["grado"] == "316L" and "NO cumple" in a["nota"] for a in r["alternativas"])


@pytest.mark.parametrize("nombre, argumentos", [
    ("buscar_stock", {"grado": "317"}),          # grado que no existe
    ("buscar_stock", {"grosor": 3}),             # argumento inventado
    ("buscar_stock", {"espesor_min": "fino"}),   # tipo incorrecto
    ("buscar_stock", {"acabado": "rugoso"}),     # acabado que no existe
    ("buscar_stock", {"almacen": "Madrid"}),     # el inventario real no tiene almacenes
    ("ficha_tecnica", {}),                       # falta un obligatorio
    ("prioridad_comercial", {"lista_ids": []}),  # herramienta retirada: no hay datos para ella
])
def test_los_errores_del_modelo_vuelven_como_mensaje(inv, nombre, argumentos):
    r, error = herramientas.ejecutar(inv, nombre, argumentos)
    assert error and r["error"]


def test_grado_desconocido_ensena_los_validos(inv):
    r, _ = herramientas.ejecutar(inv, "buscar_stock", {"grado": "acero 999"})
    assert "441" in r["error"] and "2205" in r["error"]


# --- Validador ------------------------------------------------------------------

def test_validador_distingue_inventado_y_sin_evidencia(inv):
    v = validar(f"Te ofrezco {CHAPA_316L_2B}, {BOBINA_430_BA} y {INVENTADO}.", {CHAPA_316L_2B}, inv)
    assert v.citados == [CHAPA_316L_2B, BOBINA_430_BA, INVENTADO]
    assert v.inventados == [INVENTADO] and v.sin_evidencia == [BOBINA_430_BA] and not v.ok


def test_ids_en_resultado_recorre_estructuras_anidadas():
    assert ids_en_resultado({"productos": [{"id": "A"}, {"x": [{"id": "B"}]}], "ids_desconocidos": ["C"]}) == {"A", "B"}


def test_un_numero_no_se_confunde_con_un_id(inv):
    assert validar("Son 1500 mm y 3 toneladas.", set(), inv).citados == []


# --- Agente (con modelo guionizado) ---------------------------------------------

def test_flujo_completo_sin_stock_y_transformacion(inv):
    modelo = ModeloGuionizado(
        pide("buscar_stock", **BUSCAR_316L_BA),
        pide("proponer_transformaciones", **PROPONER_316L_CORTE),
        dice(f"No hay 316L de 2 mm en 900 x 1500. Se puede cortar {CHAPA_316L_2B} (1000 x 2000)."),
    )
    r = Asistente(modelo, inv).responder("Chapa 316L brillante de 2 mm")

    assert r.verificada and r.llamadas_llm == 3
    assert [p.herramienta for p in r.traza] == ["buscar_stock", "proponer_transformaciones"]
    # El bulto transformado que cita el modelo sale del motor de reglas y pasa el validador
    assert r.traza[1].resultado["propuestas"][0]["ruta"] == "corte" and r.validacion.ok
    assert [p["id"] for p in r.productos] == [CHAPA_316L_2B]
    assert r.productos[0]["acabado"] == "2B"  # la tabla sale de los datos, no del texto
    # El modelo recibio el resultado de la herramienta en la vuelta siguiente
    assert modelo.mensajes_recibidos[1][-1]["rol"] == "herramientas"


def test_id_inventado_se_corrige_al_segundo_intento(inv):
    modelo = ModeloGuionizado(
        pide("proponer_transformaciones", **PROPONER_316L_CORTE),
        dice(f"Te recomiendo {INVENTADO}."),
        dice(f"Te recomiendo {CHAPA_316L_2B}."),
    )
    r = Asistente(modelo, inv).responder("Chapa 316L BA de 2 mm")
    assert r.verificada and r.validacion.citados == [CHAPA_316L_2B]
    assert r.reintentada and r.rechazados == [INVENTADO]
    assert "Verificador" in modelo.mensajes_recibidos[2][-1]["texto"]


def test_si_insiste_en_inventar_se_sustituye_el_texto(inv):
    modelo = ModeloGuionizado(
        pide("proponer_transformaciones", **PROPONER_316L_CORTE),
        dice(f"Te recomiendo {INVENTADO}."),
        dice(f"Insisto: {INVENTADO}."),
    )
    r = Asistente(modelo, inv).responder("Chapa 316L BA de 2 mm")
    assert not r.verificada
    assert INVENTADO not in r.texto and CHAPA_316L_2B in r.texto
    assert r.validacion.ok  # el texto sustituto solo cita bultos reales
    assert r.rechazados == [INVENTADO]  # se conserva lo que cito el modelo, para enseñarlo


def test_no_puede_citar_un_bulto_real_que_no_ha_buscado(inv):
    modelo = ModeloGuionizado(dice(f"Te recomiendo {BOBINA_430_BA}."), dice(f"Sigo: {BOBINA_430_BA}."))
    r = Asistente(modelo, inv).responder("Algo de 430")
    assert not r.verificada and r.productos == []


def test_pregunta_de_aclaracion_no_llama_herramientas(inv):
    r = Asistente(ModeloGuionizado(dice("¿Qué espesor necesitas?")), inv).responder("Necesito acero")
    assert r.verificada and r.traza == [] and r.productos == []


def test_bucle_infinito_de_herramientas_se_corta(inv):
    modelo = ModeloGuionizado(*[pide("buscar_stock", grado="304") for _ in range(3)])
    r = Asistente(modelo, inv, max_pasos=3).responder("304")
    assert not r.verificada and r.llamadas_llm == 3


def test_la_conversacion_conserva_historial_y_evidencia(inv):
    conv = Conversacion()
    modelo = ModeloGuionizado(
        pide("buscar_stock", **BUSCAR_304L),
        dice(f"Te propongo {CHAPA_304L_A}."),
        dice(f"Sí, también está {CHAPA_304L_B}."),  # segunda pregunta, sin volver a buscar
    )
    asistente = Asistente(modelo, inv)
    asistente.responder("Chapa 304L 2B de 2 mm", conv)
    r = asistente.responder("¿Hay otra?", conv)
    assert r.verificada and [p["id"] for p in r.productos] == [CHAPA_304L_B]
    assert [m["rol"] for m in conv.mensajes] == ["usuario", "asistente", "herramientas", "asistente", "usuario", "asistente"]


def test_si_el_proveedor_falla_la_conversacion_queda_como_estaba(inv):
    from asistente.proveedor import ErrorProveedor

    class ModeloCaido:
        def completar(self, sistema, mensajes, herramientas):
            raise ErrorProveedor("sin red")

    conv = Conversacion()
    with pytest.raises(ErrorProveedor):
        Asistente(ModeloCaido(), inv).responder("Chapa 316", conv)
    assert conv.mensajes == [] and conv.evidencia == set()


# --- Roles ------------------------------------------------------------------------

class ModeloQueApunta(ModeloGuionizado):
    """Como el guionizado, pero guarda tambien el prompt y las herramientas que recibe."""

    def completar(self, sistema, mensajes, herramientas):
        self.sistemas = getattr(self, "sistemas", []) + [sistema]
        self.herramientas = [h["nombre"] for h in herramientas]
        return super().completar(sistema, mensajes, herramientas)


def test_los_dos_roles_tienen_las_herramientas_del_reto():
    for rol in (roles.COMERCIAL, roles.CLIENTE):
        assert {h["nombre"] for h in herramientas.esquemas(rol)} == {"buscar_catalogo", "buscar_stock", "ficha_tecnica",
                                                                        "proponer_transformaciones"}


def test_herramienta_inexistente_no_revela_nada(inv):
    r, error = herramientas.ejecutar(inv, "borrar_stock", {}, roles.CLIENTE)
    assert error and "No existe" in r["error"]


def test_asistente_del_cliente_usa_su_prompt(inv):
    modelo = ModeloQueApunta(
        pide("buscar_stock", grado="430", formato="fleje", acabado="BA"),
        dice(f"Hay disponible {FLEJE_430_BA}."))
    r = Asistente(modelo, inv, rol=roles.CLIENTE).responder("¿Tenéis fleje 430 BA?")
    assert modelo.sistemas[0] == roles.CLIENTE.sistema
    assert r.verificada and [p["id"] for p in r.productos] == [FLEJE_430_BA]


def test_los_prompts_no_hablan_de_datos_que_no_existen():
    for rol in (roles.COMERCIAL, roles.CLIENTE):
        texto = rol.sistema.lower()
        # Almacén y precio solo aparecen para decir que NO hay ese dato.
        assert "prioridad" not in texto and "rotación" not in texto and "margen" not in texto
        assert "sin datos (precio, plazo, almacén" in texto


def test_con_rol_conserva_modelo_y_datos(inv):
    base = Asistente(ModeloGuionizado(dice("Hola")), inv)
    cliente = base.con_rol(roles.CLIENTE)
    assert base.rol is roles.COMERCIAL and cliente.rol is roles.CLIENTE and cliente.inventario is inv


# --- Cortesia -------------------------------------------------------------------

@pytest.mark.parametrize("texto", ["hola", "Hola!", "buenos días", "Buenas tardes, ¿qué tal?", "hello"])
def test_saludo_se_contesta_sin_modelo_ni_productos(inv, texto):
    # Un modelo guionizado vacio falla si se le llama: el saludo no debe llegar al modelo.
    modelo = ModeloGuionizado()
    r = Asistente(modelo, inv).responder(texto)
    assert r.productos == [] and r.traza == [] and r.verificada
    assert r.texto.startswith("¡Hola!") and "chapa" in r.texto.lower()
    assert modelo.mensajes_recibidos == []


def test_gracias_se_contesta_sin_modelo(inv):
    r = Asistente(ModeloGuionizado(), inv).responder("muchas gracias")
    assert r.texto.startswith("De nada") and r.productos == []


@pytest.mark.parametrize("texto", ["hola, necesito chapa 316", "hola 304", "buenas, ¿tenéis tubo en Madrid?"])
def test_saludo_con_consulta_va_al_modelo(inv, texto):
    modelo = ModeloGuionizado(dice("Te busco eso."))
    r = Asistente(modelo, inv).responder(texto)
    assert r.texto == "Te busco eso." and len(modelo.mensajes_recibidos) == 1


def test_saludo_queda_en_la_conversacion(inv):
    conv = Conversacion()
    modelo = ModeloGuionizado(dice("Vale."))
    asistente = Asistente(modelo, inv)
    asistente.responder("hola", conv)
    asistente.responder("chapa 316", conv)
    # El modelo ve el saludo y la respuesta fija como historia normal.
    assert len(modelo.mensajes_recibidos[0]) == 3


# --- Eventos de progreso ----------------------------------------------------------

def test_el_agente_avisa_de_cada_paso_en_orden(inv):
    eventos = []
    modelo = ModeloGuionizado(pide("buscar_stock", **BUSCAR_316L_BA), dice("No hay 316L BA de 2 mm."))
    Asistente(modelo, inv).responder("chapa 316L BA de 2 mm", al_evento=lambda t, d: eventos.append((t, d)))
    assert [t for t, _ in eventos] == ["modelo", "herramienta", "resultado", "modelo", "verificando"]
    assert eventos[1][1]["nombre"] == "buscar_stock" and eventos[1][1]["argumentos"]["acabado"] == "BA"
    assert eventos[2][1] == {"nombre": "buscar_stock", "productos": 0, "error": False}


def test_el_agente_avisa_cuando_el_verificador_rechaza(inv):
    eventos = []
    modelo = ModeloGuionizado(dice(f"Te ofrezco {INVENTADO}."), dice("No tengo nada verificado."))
    Asistente(modelo, inv).responder("chapa", al_evento=lambda t, d: eventos.append((t, d)))
    assert ("rechazo", {"ids": 1}) in eventos


# --- Adjuntos (imagenes y PDF que lee el modelo) ------------------------------------

FOTO = {"tipo": "imagen", "media_type": "image/png", "datos": "iVBORw0KGgo="}
PDF = {"tipo": "pdf", "media_type": "application/pdf", "datos": "JVBERi0xLjQ="}


def test_el_adjunto_llega_al_modelo_en_el_mensaje_del_usuario(inv):
    modelo = ModeloGuionizado(dice("Veo un pedido de 316L."))
    Asistente(modelo, inv).responder("¿Qué me piden?", adjuntos=[FOTO])
    mensaje = modelo.mensajes_recibidos[0][0]
    assert mensaje["texto"] == "¿Qué me piden?" and mensaje["adjuntos"] == [FOTO]


def test_un_adjunto_sin_texto_pide_responder_segun_lo_que_pone(inv):
    modelo = ModeloGuionizado(dice("Te busco eso."))
    Asistente(modelo, inv).responder("", adjuntos=[PDF])
    assert modelo.mensajes_recibidos[0][0]["texto"] == agente.TEXTO_SOLO_ADJUNTO


def test_hola_con_un_adjunto_no_es_un_saludo(inv):
    modelo = ModeloGuionizado(dice("Te busco eso."))
    r = Asistente(modelo, inv).responder("hola", adjuntos=[FOTO])
    assert r.texto == "Te busco eso." and len(modelo.mensajes_recibidos) == 1


def test_anthropic_manda_imagen_y_pdf_como_bloques_antes_del_texto():
    from asistente.proveedor import ProveedorAnthropic, msg_usuario
    m = ProveedorAnthropic._mensaje(msg_usuario("¿Qué es?", [FOTO, PDF]))
    assert [b["type"] for b in m["content"]] == ["image", "document", "text"]
    assert m["content"][0]["source"] == {"type": "base64", "media_type": "image/png", "data": FOTO["datos"]}


def test_el_adaptador_openai_manda_imagenes_y_rechaza_pdf():
    from asistente.proveedor import ErrorProveedor, ProveedorCompatibleOpenAI, msg_usuario
    m = ProveedorCompatibleOpenAI._mensajes(msg_usuario("¿Qué es?", [FOTO]))[0]
    assert m["content"][0]["image_url"]["url"].startswith("data:image/png;base64,")
    with pytest.raises(ErrorProveedor):
        ProveedorCompatibleOpenAI._mensajes(msg_usuario("¿Qué es?", [PDF]))


# --- Personalidad y conducta (acordadas por el equipo el 26/11) --------------------

def test_el_prompt_fija_la_personalidad():
    sistema = roles.COMERCIAL.sistema
    assert "Trata siempre de usted" in sistema and "sea cliente o comercial" in sistema
    assert "Respuestas cortas pero con sentido" in sistema and "No sigas una plantilla" in sistema
    # Varias preguntas a lo largo de la conversacion; ya no "una sola pregunta".
    assert "varias preguntas" in sistema and "una sola pregunta" not in sistema
    # Si no hay lo pedido, acercamiento; ya no "sin ofrecer productos".
    assert "No te quedes en un \"no hay\"" in sistema and "sin ofrecer productos" not in sistema
    assert "ofrece lo más cercano que sí hay" in sistema and "Nunca inventes" in sistema


def test_publicos_y_niveles_llegan_al_prompt_sin_etiquetar():
    sistema = roles.COMERCIAL.sistema
    assert all(p["como"] in sistema for p in dominio.PUBLICOS)
    assert all(n["como"] in sistema for n in dominio.NIVELES)
    assert "no lo nombres ni lo etiquetes" in sistema and "nunca el fondo" in sistema
    cliente, comercial = (p["como"] for p in dominio.PUBLICOS)
    assert "nunca una que incumpla un requisito" in cliente and "presupuesto" in cliente
    assert "opciones parecidas" in cliente and "opciones parecidas" in comercial
    assert "tutéale" not in comercial


@pytest.mark.parametrize("texto", ["hola", "gracias"])
def test_los_textos_fijos_tratan_de_usted(inv, texto):
    r = Asistente(ModeloGuionizado(), inv).responder(texto)
    for tuteo in ("Puedes", "puedes", "necesitas", "pregúntame", " te ", "Pega "):
        assert tuteo not in r.texto, tuteo


def test_sin_conocimientos_pregunta_antes_y_luego_recomienda(inv):
    # Guion: primero pregunta (sin herramientas), con el uso claro busca y recomienda.
    r, _ = herramientas.ejecutar(inv, "buscar_stock", {"grado": "316L", "formato": "chapa"})
    recomendado = r["productos"][0]["id"]
    modelo = ModeloGuionizado(
        dice("Para elegir bien: ¿dónde va a estar, en interior o cerca del mar? ¿Qué medidas necesita?"),
        pide("buscar_stock", grado="316L", formato="chapa"),
        dice(f"Para exterior junto al mar le recomiendo {recomendado}, acero 316L, que aguanta el agua salada."))
    asistente, conv = Asistente(modelo, inv), Conversacion()
    primera = asistente.responder("Quiero acero que no se oxide para una barandilla", conv)
    assert primera.traza == [] and primera.texto.rstrip().endswith("?") and primera.productos == []
    segunda = asistente.responder("En la terraza, al lado de la playa.", conv)
    assert segunda.verificada and segunda.productos[0]["id"] == recomendado


def test_el_prompt_solo_nombra_herramientas_que_el_modelo_tiene():
    # Si se desactiva una herramienta (p. ej. alternativas), el prompt no puede seguir mandando a usarla.
    import re
    disponibles = {h["nombre"] for h in herramientas.esquemas(roles.COMERCIAL)}
    todas = {h["nombre"] for h in herramientas.REGISTRO} | {"alternativas", "explicar_termino"}   # nombres que han existido
    citadas = {n for n in todas if re.search(rf"\b{n}\b", roles.COMERCIAL.sistema)}
    assert citadas <= disponibles, citadas - disponibles


# --- Precio y stock ante «¿tenéis X?» (T5) -------------------------------------------

def test_visitante_y_cliente_remiten_al_boton_de_precio():
    for rol in (roles.VISITANTE, roles.CLIENTE):
        s = rol.sistema
        assert "Pedir precio a un comercial" in s and "Pedir oferta" not in s
        assert "nunca des ni estimes un precio" in s.lower()


def test_el_comercial_no_inventa_precio_ni_habla_de_ofertas():
    s = roles.COMERCIAL.sistema
    assert "Pedir oferta" not in s and "Pedir precio a un comercial" not in s
    assert "el inventario no tiene precios" in s


def test_el_prompt_pide_stock_antes_de_medidas_ante_tenéis_x():
    for rol in (roles.VISITANTE, roles.CLIENTE, roles.COMERCIAL):
        s = rol.sistema
        assert "¿tenéis X?" in s and "buscar_stock antes de pedir medidas" in s
        assert "kg y nº de bultos" in s


def test_tenéis_316l_en_chapa_consulta_stock_primero_y_cita_el_total(inv):
    filtros = dict(grado="316L", formato="chapa")
    total, n = herramientas.ejecutar(inv, "buscar_stock", filtros)[0]["stock_total_kg"], 2
    texto = f"De 316L en chapa hay {total:g} kg en {n} bultos. ¿Qué espesor, ancho y cantidad necesita?"
    modelo = ModeloGuionizado(pide("buscar_stock", **filtros), dice(texto))
    r = Asistente(modelo, inv, rol=roles.CLIENTE).responder("¿Tenéis 316L en chapa?")
    assert r.traza[0].herramienta == "buscar_stock" and r.traza[0].argumentos == filtros
    assert r.verificada and r.texto == texto and f"{total:g} kg" in r.texto


def test_el_prompt_recomienda_bulto_si_la_peticion_viene_completa():
    for rol in (roles.VISITANTE, roles.CLIENTE, roles.COMERCIAL):
        s = rol.sistema
        assert "ya trae grado, formato y espesor" in s and "cita ya el bulto" in s
        assert "aunque falte la cantidad" in s and "proponer_transformaciones antes" in s
        assert "A un comercial muéstrale ya la opción principal" in s


def test_peticion_completa_cita_el_bulto_recomendado(inv):
    filtros = dict(grado="316L", formato="chapa", espesor_min=2, espesor_max=2)
    resultado = herramientas.ejecutar(inv, "buscar_stock", filtros)[0]
    bulto = resultado["productos"][0]["id"]
    texto = f"Le recomiendo el bulto {bulto}. ¿Qué cantidad necesita?"
    modelo = ModeloGuionizado(pide("buscar_stock", **filtros), dice(texto))
    r = Asistente(modelo, inv, rol=roles.COMERCIAL).responder("Chapa de 316L de 2 mm")
    assert r.verificada and r.texto == texto
    assert bulto in [p["id"] for p in r.productos]


# --- Idioma de la respuesta -------------------------------------------------------

@pytest.mark.parametrize("texto, esperado", [
    ("I need a stainless coil for car exhaust systems, 0.8 mm.", "en"),
    ("Wir brauchen Edelstahlblech 1.4301, 2 mm", "de"),
    ("Nous avons besoin de tôle inoxydable 2 mm", "fr"),
    ("Necesito chapa 304 de 2 mm", "es"),
    ("Necesito steel coil 304", "es"),      # palabras tecnicas en ingles no cambian el idioma
    ("304 2B 2 mm", "es"),
])
def test_idioma_de_la_pregunta(texto, esperado):
    assert dominio.idioma(texto) == esperado


def test_si_preguntan_en_ingles_el_prompt_lleva_la_nota_de_idioma(inv):
    modelo = ModeloQueApunta(dice("We have it."))
    Asistente(modelo, inv).responder("Do you have 316L sheet 2 mm in stock?")
    assert modelo.sistemas[0].startswith(roles.COMERCIAL.sistema) and "inglés" in modelo.sistemas[0]
    modelo = ModeloQueApunta(dice("Sí."))
    Asistente(modelo, inv).responder("¿Tenéis chapa 316L de 2 mm?")
    assert modelo.sistemas[0] == roles.COMERCIAL.sistema       # en español no cambia nada (misma cache)


def test_acercamientos_con_sentido_y_cierre_del_cliente():
    sistema = roles.COMERCIAL.sistema
    assert "Lo parecido tiene que poder servir para lo mismo" in sistema
    assert "no ofrezcas chapa ni fleje para fabricarlo" in sistema
    assert "«presupuesto»" in dominio.PUBLICOS[0]["como"] and "quotation" in dominio.PUBLICOS[0]["como"]


def test_tecnicismos_al_comercial_si_al_cliente_lego_no():
    # 26/11 (Luis): el argumento tecnico es importante para el comercial, aunque sea nuevo.
    comercial = dominio.PUBLICOS[1]["como"]
    assert "argumento técnico de venta" in comercial and "PREN" in comercial
    conocedor = next(n for n in dominio.NIVELES if n["nivel"] == "Conocedor del sector")["como"]
    assert "PREN" in conocedor and "sin cifras" not in conocedor
    lego = next(n for n in dominio.NIVELES if n["nivel"] == "Sin conocimientos técnicos")["como"]
    assert "a un cliente sin conocimientos, nada de índices" in lego


# --- Correo pegado en otro idioma (demo multilingue) --------------------------------

def test_comercial_que_pega_un_correo_en_aleman_recibe_respuesta_en_espanol():
    texto = ("Me ha llegado esto de un cliente de Stuttgart, ¿qué le ofrezco?\n"
             "Sehr geehrte Damen und Herren,\nwir benötigen 3 t Edelstahlblech 1.4301, Oberfläche 2B, 2 mm.")
    assert dominio.idiomas(texto) == ("es", "de")
    nota = dominio.nota_idioma(texto)
    assert "Contéstale a él en español" in nota and "borrador" in nota and "alemán" in nota


def test_cliente_que_escribe_en_otro_idioma_recibe_todo_en_su_idioma():
    texto = "Sehr geehrte Damen und Herren,\nwir benötigen 3 t Edelstahlblech 1.4301, 2 mm.\nBitte Angebot."
    assert dominio.idiomas(texto) == ("de", "de") and "TODA la respuesta" in dominio.nota_idioma(texto)


def test_pedido_en_espanol_de_varias_lineas_no_lleva_nota():
    texto = "Necesito para un cliente:\n- chapa 304 2B de 2 mm, 3 t\n- bobina 430 BA de 0,5 mm"
    assert dominio.idiomas(texto) == ("es", "es") and dominio.nota_idioma(texto) == ""


def test_combinar_en_buscar_stock_prefiere_bultos_sin_cortar():
    # Dos chapas a medida (1.735 + 1.490 kg) llegan a 3 t sin cortar; la de 1.708 kg habria que cortarla.
    # Antes se elegian las mas pesadas sin mirar el corte (encontrado en la demo multilingue, 26/11).
    from conftest import excel, fichas_prueba
    from asistente.datos_reto import InventarioReto
    filas = [
        (1, 1735, "304", "1.4301", "2B", "2B", "N", "2,00", "-", "-", "1.250,0", 1, "2.500"),   # exacta
        (2, 1708, "304", "1.4301", "2B", "2B", "N", "2,00", "-", "-", "1.500,0", 1, "3.000"),   # hay que cortar
        (3, 1490, "304", "1.4301", "2B", "2B", "N", "2,00", "-", "-", "1.250,0", 1, "2.500"),   # exacta
    ]
    inv = InventarioReto(contenido=excel(filas), lista_fichas=fichas_prueba())
    r, error = herramientas.ejecutar(inv, "buscar_stock", dict(grado="304", formato="chapa", espesor_min=2,
                                     espesor_max=2, ancho_min=1250, largo_min=2500, cantidad_kg=3000))
    assert not error and [b["id"] for b in r["combinacion"]["bultos"]] == ["B-1", "B-3"]
    # Si con las exactas no llega, entra la que hay que cortar.
    r, _ = herramientas.ejecutar(inv, "buscar_stock", dict(grado="304", formato="chapa", espesor_min=2,
                                 espesor_max=2, ancho_min=1250, largo_min=2500, cantidad_kg=4000))
    assert {b["id"] for b in r["combinacion"]["bultos"]} == {"B-1", "B-2", "B-3"}
