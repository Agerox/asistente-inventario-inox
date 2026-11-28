"""Tests de la API HTTP y la PWA. Sin LLM ni red: modelo guionizado y almacen en memoria.

Uso:  python -m pytest
"""

import json
import sqlite3

import pytest
from conftest import FILAS, excel, fichas_prueba
from fastapi.testclient import TestClient

from asistente import config, roles
from asistente.agente import Asistente
from asistente.datos_reto import InventarioReto
from asistente.proveedor import NOMBRES, ErrorProveedor
from servidor import avisos
from servidor.almacen import AlmacenApp
from servidor.api import crear_app
from test_asistente import (CHAPA_316L_2B, FLEJE_430_BA, PROPONER_316L_CORTE, BUSCAR_316L_BA, ModeloGuionizado,
                            dice, pide)


def _claves(valor) -> set:
    """Todas las claves de diccionarios anidados, para comprobar que un dato no viaja."""
    if isinstance(valor, dict):
        return set(valor) | {c for v in valor.values() for c in _claves(v)}
    if isinstance(valor, list):
        return {c for v in valor for c in _claves(v)}
    return set()


def inventario(filas=FILAS) -> InventarioReto:
    return InventarioReto(contenido=excel(filas), lista_fichas=fichas_prueba())


def guion_sin_stock():
    return (pide("buscar_stock", **BUSCAR_316L_BA),
            pide("proponer_transformaciones", **PROPONER_316L_CORTE),
            dice(f"No hay 316L BA de 2 mm. Se puede cortar {CHAPA_316L_2B} si acepta 2B."))


def guion_430():
    return (pide("buscar_stock", grado="430", formato="fleje", acabado="BA"),
            dice(f"Hay disponible {FLEJE_430_BA}."))


def cliente_http(*guion, inv=None, modelo=None, perfil="comercial"):
    inv = inv or inventario()
    modelo = modelo or ModeloGuionizado(*guion)
    app = crear_app(Asistente(modelo, inv), AlmacenApp(":memory:"), perfil_por_defecto=perfil)
    return TestClient(app)


def entrar(http: TestClient, usuario: str = "") -> dict:
    """Abre la sesion anonima del navegador (ya no hay usuarios: el argumento se ignora)."""
    r = http.get("/api/yo")
    assert r.status_code == 200, r.text
    return r.json()


# --- Sesion -----------------------------------------------------------------------

def test_se_entra_sin_login_con_una_sesion_anonima():
    # Un chat unico para todo el equipo: no hay usuarios ni clave. La cookie solo
    # guarda el estado de este navegador y no es legible desde JavaScript.
    modelo = ModeloGuionizado(dice("Te lo busco."))
    http = cliente_http(modelo=modelo)
    r = http.get("/api/yo")
    assert r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower()
    assert {m["id"] for m in r.json()["modelos"]} == set(NOMBRES)
    # (un saludo suelto se contesta sin modelo: aqui hace falta una consulta real)
    assert http.post("/api/preguntar", json={"pregunta": "chapa 316"}).json()["texto"] == "Te lo busco."
    assert http.post("/api/login", json={"usuario": "x", "clave": "x"}).status_code in (404, 405)


# --- Chat por rol -----------------------------------------------------------------

def test_recibe_razonamiento_y_datos_del_bulto():
    http = cliente_http(*guion_430())
    entrar(http)
    r = http.post("/api/preguntar", json={"pregunta": "fleje 430 brillante"}).json()
    assert r["verificada"] and r["productos"][0]["id"] == FLEJE_430_BA
    assert {"stock_kg", "norma", "ancho_mm"} <= set(r["productos"][0])
    assert [p["herramienta"] for p in r["razonamiento"]["traza"]] == ["buscar_stock"]


def test_cada_sesion_tiene_su_conversacion():
    modelo = ModeloGuionizado(dice("Primera"), dice("Segunda"))
    app = crear_app(Asistente(modelo, inventario()), AlmacenApp(":memory:"), perfil_por_defecto="comercial")
    a, b = TestClient(app), TestClient(app)
    entrar(a, "comercial")
    entrar(b, "cliente")
    a.post("/api/preguntar", json={"pregunta": "Hola desde A"})
    b.post("/api/preguntar", json={"pregunta": "Hola desde B"})
    # El segundo usuario empieza de cero: el modelo solo ve su pregunta.
    assert [m.get("texto") for m in modelo.mensajes_recibidos[1]] == ["Hola desde B"]


def test_error_del_modelo_devuelve_502_y_se_puede_reintentar():
    class FallaUnaVez(ModeloGuionizado):
        def completar(self, sistema, mensajes, herramientas):
            if not getattr(self, "fallado", False):
                self.fallado = True
                raise ErrorProveedor("Clave de API no válida.")
            return super().completar(sistema, mensajes, herramientas)

    modelo = FallaUnaVez(dice("Ahora sí."))
    http = cliente_http(modelo=modelo)
    entrar(http, "comercial")
    r = http.post("/api/preguntar", json={"pregunta": "chapa 316"})
    assert r.status_code == 502 and "Clave" in r.json()["detail"]
    assert http.post("/api/preguntar", json={"pregunta": "chapa 316"}).json()["texto"] == "Ahora sí."
    assert [m["rol"] for m in modelo.mensajes_recibidos[0]] == ["usuario"]   # sin la pregunta duplicada


def test_nueva_conversacion_borra_el_historial():
    modelo = ModeloGuionizado(dice("Uno"), dice("Dos"))
    http = cliente_http(modelo=modelo)
    entrar(http, "comercial")
    http.post("/api/preguntar", json={"pregunta": "primera"})
    http.post("/api/conversacion/nueva")
    http.post("/api/preguntar", json={"pregunta": "segunda"})
    assert len(modelo.mensajes_recibidos[1]) == 1


# --- Historial de conversaciones ------------------------------------------------

def test_cada_conversacion_se_guarda_con_titulo_y_turnos():
    http = cliente_http(*guion_sin_stock())
    entrar(http, "comercial")
    r = http.post("/api/preguntar", json={"pregunta": "  Necesito chapa 316L\n brillante de 2 mm  "}).json()
    lista = http.get("/api/conversaciones").json()
    assert [c["id"] for c in lista] == [r["conversacion"]]
    assert lista[0]["titulo"] == "Necesito chapa 316L brillante de 2 mm"
    guardada = http.get(f"/api/conversaciones/{r['conversacion']}").json()
    assert [t["pregunta"] for t in guardada["turnos"]] == ["  Necesito chapa 316L\n brillante de 2 mm  "]
    # Se guarda lo que vio el usuario, con sus productos y razonamiento, sin botones de aviso.
    assert guardada["turnos"][0]["respuesta"]["texto"] == r["texto"]
    assert guardada["turnos"][0]["respuesta"]["productos"] == r["productos"]
    assert guardada["turnos"][0]["respuesta"]["sin_stock"] == []


def test_titulo_largo_se_recorta():
    http = cliente_http(dice("Vale."))
    entrar(http, "comercial")
    http.post("/api/preguntar", json={"pregunta": "palabra " * 30})
    titulo = http.get("/api/conversaciones").json()[0]["titulo"]
    assert len(titulo) == 60 and titulo.endswith("…")


def test_seguir_una_conversacion_antigua_y_empezar_otra():
    modelo = ModeloGuionizado(dice("Uno"), dice("Dos"), dice("Tres"))
    http = cliente_http(modelo=modelo)
    entrar(http, "comercial")
    primera = http.post("/api/preguntar", json={"pregunta": "primera"}).json()["conversacion"]
    http.post("/api/conversacion/nueva")
    segunda = http.post("/api/preguntar", json={"pregunta": "segunda"}).json()["conversacion"]
    assert segunda != primera
    # Volver a la primera: el modelo recibe su historial, no el de la segunda.
    r = http.post("/api/preguntar", json={"pregunta": "tercera", "conversacion": primera}).json()
    assert r["conversacion"] == primera
    assert [m.get("texto") for m in modelo.mensajes_recibidos[2]] == ["primera", "Uno", "tercera"]
    # La mas reciente sale primero, como en claude.ai.
    assert [c["id"] for c in http.get("/api/conversaciones").json()] == [primera, segunda]


def test_el_historial_es_comun_a_todo_el_equipo():
    modelo = ModeloGuionizado(dice("Uno"), dice("Dos"))
    app = crear_app(Asistente(modelo, inventario()), AlmacenApp(":memory:"), perfil_por_defecto="comercial")
    a, b = TestClient(app), TestClient(app)
    conv = a.post("/api/preguntar", json={"pregunta": "pregunta de A"}).json()["conversacion"]
    # Otro navegador ve la conversacion y puede seguirla.
    assert [c["id"] for c in b.get("/api/conversaciones").json()] == [conv]
    assert b.post("/api/preguntar", json={"pregunta": "sigue B", "conversacion": conv}).json()["conversacion"] == conv
    assert len(a.get(f"/api/conversaciones/{conv}").json()["turnos"]) == 2


def test_borrar_conversacion():
    http = cliente_http(dice("Uno"), dice("Dos"))
    entrar(http, "comercial")
    conv = http.post("/api/preguntar", json={"pregunta": "primera"}).json()["conversacion"]
    assert http.delete(f"/api/conversaciones/{conv}").json() == {"ok": True}
    assert http.get("/api/conversaciones").json() == []
    assert http.get(f"/api/conversaciones/{conv}").status_code == 404
    # La siguiente pregunta empieza una conversacion nueva.
    assert http.post("/api/preguntar", json={"pregunta": "otra"}).json()["conversacion"] != conv


def test_un_fallo_del_modelo_no_crea_conversacion_vacia():
    class Falla(ModeloGuionizado):
        def completar(self, sistema, mensajes, herramientas):
            raise ErrorProveedor("Sin servicio.")

    http = cliente_http(modelo=Falla())
    entrar(http, "comercial")
    assert http.post("/api/preguntar", json={"pregunta": "chapa 316"}).status_code == 502
    assert http.get("/api/conversaciones").json() == []


def test_conversacion_se_retoma_tras_reiniciar_el_servidor():
    """Sesion nueva y contexto vacio en memoria: se reconstruye desde el historial."""
    almacen = AlmacenApp(":memory:")
    antes = TestClient(crear_app(Asistente(ModeloGuionizado(*guion_sin_stock()), inventario()), almacen, perfil_por_defecto="comercial"))
    entrar(antes, "comercial")
    conv = antes.post("/api/preguntar", json={"pregunta": "chapa 316L brillante de 2 mm"}).json()["conversacion"]

    # El modelo cita el id de la respuesta anterior sin volver a buscar: el
    # validador lo acepta porque la evidencia se guardo con la conversacion.
    modelo = ModeloGuionizado(dice(f"Sí, {CHAPA_316L_2B} sigue siendo la mejor opción."))
    despues = TestClient(crear_app(Asistente(modelo, inventario()), almacen, perfil_por_defecto="comercial"))
    entrar(despues, "comercial")
    r = despues.post("/api/preguntar", json={"pregunta": "¿y la primera opción?", "conversacion": conv}).json()
    assert r["verificada"] and r["conversacion"] == conv
    assert [m["rol"] for m in modelo.mensajes_recibidos[0]] == ["usuario", "asistente", "usuario"]
    assert modelo.mensajes_recibidos[0][0]["texto"] == "chapa 316L brillante de 2 mm"
    assert len(despues.get(f"/api/conversaciones/{conv}").json()["turnos"]) == 2


# --- Perfiles e historial por usuario (T1) ------------------------------------------

def dos_navegadores(*guion):
    """Dos clientes HTTP con cookies distintas sobre la misma app y el mismo almacen (perfil por defecto)."""
    app = crear_app(Asistente(ModeloGuionizado(*guion), inventario()), AlmacenApp(":memory:"))
    return TestClient(app), TestClient(app)


def test_una_sesion_nueva_es_visitante_con_usuario_propio():
    a, b = dos_navegadores()
    ya, yb = a.get("/api/yo").json(), b.get("/api/yo").json()
    assert ya["rol"] == "visitante" and ya["ve_razonamiento"] is False
    assert ya["usuario"].startswith("anon-") and ya["usuario"] != yb["usuario"]
    assert a.cookies["sesion"] not in ya["usuario"]   # el usuario no es el token de la cookie


def test_un_visitante_no_ve_conversaciones_avisos_ni_notificaciones_de_otro():
    a, b = dos_navegadores(*guion_sin_stock())
    conv = a.post("/api/preguntar", json={"pregunta": "chapa 316L brillante de 2 mm"}).json()["conversacion"]
    assert a.post("/api/avisos", json={"busqueda": 0}).status_code == 200
    b.get("/api/yo")
    assert [c["id"] for c in a.get("/api/conversaciones").json()] == [conv]
    assert b.get("/api/conversaciones").json() == []
    assert b.get(f"/api/conversaciones/{conv}").status_code == 404
    assert b.delete(f"/api/conversaciones/{conv}").status_code == 404
    assert len(a.get("/api/avisos").json()) == 1 and b.get("/api/avisos").json() == []


def test_las_notificaciones_son_de_su_dueño():
    almacen = AlmacenApp(":memory:")
    app = crear_app(Asistente(ModeloGuionizado(), inventario()), almacen)
    a, b = TestClient(app), TestClient(app)
    usuario_a = a.get("/api/yo").json()["usuario"]
    b.get("/api/yo")
    almacen.notificar(usuario_a, "Hay stock", "316L")
    almacen.notificar("rol:comercial", "Para el comercial", "x")
    assert [n["titulo"] for n in a.get("/api/notificaciones").json()] == ["Hay stock"]
    assert b.get("/api/notificaciones").json() == []


def test_el_comercial_ve_todos_los_avisos_y_las_notificaciones_de_su_rol():
    almacen = AlmacenApp(":memory:")
    modelo = ModeloGuionizado(*guion_sin_stock())
    visitante = TestClient(crear_app(Asistente(modelo, inventario()), almacen))
    visitante.post("/api/preguntar", json={"pregunta": "chapa 316L brillante de 2 mm"})
    visitante.post("/api/avisos", json={"busqueda": 0})
    comercial = TestClient(crear_app(Asistente(ModeloGuionizado(), inventario()), almacen,
                                     perfil_por_defecto="comercial"))
    almacen.notificar("rol:comercial", "Para comerciales", "x")
    assert len(comercial.get("/api/avisos").json()) == 1
    assert [n["titulo"] for n in comercial.get("/api/notificaciones").json()] == ["Para comerciales"]
    assert visitante.get("/api/notificaciones").json() == []


def test_un_visitante_no_recibe_razonamiento():
    http = cliente_http(*guion_430(), perfil="visitante")
    r = http.post("/api/preguntar", json={"pregunta": "fleje 430 brillante"}).json()
    assert r["verificada"] and r["productos"][0]["id"] == FLEJE_430_BA
    assert "razonamiento" not in r

    http = cliente_http(*guion_430(), perfil="visitante")
    lineas = http.post("/api/preguntar/vivo", json={"pregunta": "fleje 430 brillante"}).text.splitlines()
    eventos = [json.loads(linea) for linea in lineas]
    final = next(e for e in eventos if e["tipo"] == "respuesta")
    assert "razonamiento" not in final["datos"]
    # Los pasos no llevan el resultado de las herramientas ni la traza.
    assert not any({"resultado", "traza", "razonamiento"} & set(e) for e in eventos)


def test_perfil_por_defecto_comercial_vuelve_al_chat_comun_con_razonamiento():
    http = cliente_http(*guion_430(), perfil="comercial")
    assert http.get("/api/yo").json()["rol"] == "comercial"
    assert "razonamiento" in http.post("/api/preguntar", json={"pregunta": "fleje 430 brillante"}).json()


def test_perfil_desconocido_es_un_error_claro():
    with pytest.raises(ValueError, match="Perfil desconocido"):
        crear_app(Asistente(ModeloGuionizado(), inventario()), AlmacenApp(":memory:"), perfil_por_defecto="jefe")


# --- Selector de modelo ------------------------------------------------------------

def app_con_dos_modelos(defecto, otro):
    """El asistente inicial atiende con el proveedor por defecto; la fabrica da el otro."""
    otro_nombre = next(n for n in NOMBRES if n != config.PROVEEDOR)
    fabrica = {otro_nombre: otro}.__getitem__
    app = crear_app(Asistente(defecto, inventario()), AlmacenApp(":memory:"), fabrica=fabrica,
                    perfil_por_defecto="comercial")
    return app, otro_nombre


def test_el_comercial_cambia_de_modelo_solo_en_su_sesion():
    defecto, otro = ModeloGuionizado(dice("Del defecto"), dice("Del defecto otra vez")), ModeloGuionizado(dice("Del otro"))
    app, otro_nombre = app_con_dos_modelos(defecto, otro)
    a, b = TestClient(app), TestClient(app)
    yo = entrar(a, "comercial")
    entrar(b, "comercial")
    assert yo["modelo"] == config.PROVEEDOR and {m["id"] for m in yo["modelos"]} == set(NOMBRES)

    assert a.post("/api/modelo", json={"proveedor": otro_nombre}).json()["modelo"] == otro_nombre
    r = a.post("/api/preguntar", json={"pregunta": "chapa 316"}).json()
    assert r["texto"] == "Del otro" and r["razonamiento"]["modelo"] == NOMBRES[otro_nombre]
    # La otra sesion sigue con el modelo por defecto.
    assert b.post("/api/preguntar", json={"pregunta": "chapa 316"}).json()["texto"] == "Del defecto"


def test_modelo_desconocido():
    http = cliente_http()
    entrar(http, "comercial")
    assert http.post("/api/modelo", json={"proveedor": "gpt-inventado"}).status_code == 400


def test_cambiar_de_modelo_a_mitad_de_conversacion_la_continua_en_texto():
    """Los mensajes internos de un proveedor no se mandan al otro: se reconstruye el contexto."""
    otro = ModeloGuionizado(dice(f"Sigo recomendando {CHAPA_316L_2B}."))
    app, otro_nombre = app_con_dos_modelos(ModeloGuionizado(*guion_sin_stock()), otro)
    http = TestClient(app)
    entrar(http, "comercial")
    conv = http.post("/api/preguntar", json={"pregunta": "chapa 316L brillante de 2 mm"}).json()["conversacion"]
    http.post("/api/modelo", json={"proveedor": otro_nombre})
    r = http.post("/api/preguntar", json={"pregunta": "¿seguro?", "conversacion": conv}).json()
    assert [m["rol"] for m in otro.mensajes_recibidos[0]] == ["usuario", "asistente", "usuario"]
    assert r["verificada"] and r["conversacion"] == conv


# --- Ofertas ----------------------------------------------------------------------

# --- Avisos de reposicion -----------------------------------------------------------

def test_respuesta_sin_stock_ofrece_aviso_con_los_criterios_buscados():
    http = cliente_http(*guion_sin_stock())
    entrar(http, "cliente")
    r = http.post("/api/preguntar", json={"pregunta": "chapa 316L brillante de 2 mm"}).json()
    assert r["sin_stock"] == [{"busqueda": 0, "descripcion": "316L chapa acabado BA 2 mm"}]
    a = http.post("/api/avisos", json={"busqueda": 0})
    assert a.status_code == 200
    assert http.get("/api/avisos").json()[0]["criterios"]["grado"] == "316L"
    assert http.post("/api/avisos", json={"busqueda": 5}).status_code == 404


def test_comprobar_avisos_sin_stock_no_cumple():
    http = cliente_http(*guion_sin_stock())
    entrar(http)
    http.post("/api/preguntar", json={"pregunta": "chapa 316L brillante de 2 mm"})
    http.post("/api/avisos", json={"busqueda": 0})
    assert http.post("/api/avisos/comprobar").json() == {"cumplidos": []}


def bulto_316l_ba(peso):
    """Un bulto nuevo que llega al almacen: chapa 316L BA de 2 mm."""
    return (100, peso, "316L", "1.4404", "BA", "BA", "N", "2,00", "-", "-", "1.000,0", 1, "2.000")


def test_al_reponer_stock_se_cumple_el_aviso_y_se_notifica():
    almacen = AlmacenApp(":memory:")
    criterios = {"grado": "316L", "formato": "chapa", "acabado": "BA", "espesor_min": 2.0, "espesor_max": 2.0,
                 "cantidad_kg": 2000.0}
    aviso_id = almacen.crear_aviso("cliente", criterios)

    assert avisos.comprobar(almacen, inventario()) == []
    # Llega un bulto, pero no alcanza los 2.000 kg pedidos: el aviso sigue pendiente.
    assert avisos.comprobar(almacen, inventario(FILAS + [bulto_316l_ba(1000)])) == []

    cumplidos = avisos.comprobar(almacen, inventario(FILAS + [bulto_316l_ba(2500)]))
    assert [a["id"] for a in cumplidos] == [aviso_id]
    assert almacen.avisos(pendientes=True) == []
    assert almacen.avisos()[0]["cumplido"]   # queda como registro de demanda
    assert "316L" in almacen.notificaciones("cliente", "cliente")[0]["texto"]
    # Una segunda comprobacion no vuelve a notificar.
    assert avisos.comprobar(almacen, inventario(FILAS + [bulto_316l_ba(2500)])) == []


def test_describir_criterios():
    assert avisos.describir({"grado": "304", "formato": "bobina", "espesor_min": 1.0, "espesor_max": 2.0}) == \
        "304 bobina espesor desde 1 mm hasta 2 mm"
    assert avisos.describir({}) == "cualquier material"


# --- PWA --------------------------------------------------------------------------

def test_sirve_la_pwa():
    http = cliente_http()
    assert "manifest.webmanifest" in http.get("/").text
    manifest = http.get("/manifest.webmanifest").json()
    assert manifest["display"] == "standalone" and {i["sizes"] for i in manifest["icons"]} == {"192x192", "512x512"}
    sw = http.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["content-type"]
    assert http.get("/iconos/icono-512.png").headers["content-type"] == "image/png"
    # Cada carga revalida la PWA: un cambio se ve sin borrar la cache del navegador.
    assert all(http.get(r).headers["cache-control"] == "no-cache" for r in ("/", "/app.js", "/estilos.css"))
    # El reto pide interfaz por voz y texto: el boton de dictado viene en la carcasa.
    assert 'id="btn-microfono"' in http.get("/").text
    # Pregunta desde imagen: boton en la carcasa y lector OCR con version fija (no "latest").
    assert 'id="btn-mas"' in http.get("/").text and 'capture="environment"' in http.get("/").text
    # Aviso cuando la respuesta llega con la app en segundo plano.
    assert "avisarSiNoMira" in http.get("/app.js").text
    # Las tablas Markdown del modelo se pintan como tabla (sin barras sueltas en el movil).
    assert "function tablaMarkdown" in http.get("/app.js").text
    # Los adjuntos los lee el modelo: no se carga ningun lector de terceros en el navegador.
    assert "tesseract" not in http.get("/app.js").text.lower() and "function anadirAdjunto" in http.get("/app.js").text


# --- Respuesta en vivo ------------------------------------------------------------

def _eventos(r):
    import json
    return [json.loads(l) for l in r.text.splitlines() if l.strip()]


def test_en_vivo_manda_los_pasos_y_al_final_la_respuesta():
    http = cliente_http(*guion_430())
    entrar(http)
    eventos = _eventos(http.post("/api/preguntar/vivo", json={"pregunta": "430 BA fina"}))
    pasos = [e["paso"] for e in eventos if e["tipo"] == "paso"]
    assert pasos[0] == "modelo" and "herramienta" in pasos and "resultado" in pasos and "verificando" in pasos
    final = eventos[-1]
    assert final["tipo"] == "respuesta" and final["datos"]["productos"][0]["id"] == FLEJE_430_BA
    # La respuesta en vivo es la misma que la normal: tambien queda en el historial.
    assert http.get("/api/conversaciones").json()


def test_en_vivo_los_pasos_no_llevan_resultados_ni_datos_internos():
    http = cliente_http(*guion_430())
    entrar(http, "comercial")
    pasos = [e for e in _eventos(http.post("/api/preguntar/vivo", json={"pregunta": "430 BA"})) if e["tipo"] == "paso"]
    # Solo que se busca y cuantos salen: nada de filas, precios, rotacion ni prioridad.
    assert not _claves(pasos) & {"resultado", "stock_kg", "ancho_mm", "norma"}
    assert any(e["paso"] == "resultado" and isinstance(e["productos"], int) for e in pasos)


def test_en_vivo_un_error_del_modelo_llega_como_evento():
    class Falla(ModeloGuionizado):
        def completar(self, sistema, mensajes, herramientas):
            raise ErrorProveedor("Sin servicio.")

    http = cliente_http(modelo=Falla())
    entrar(http, "comercial")
    final = _eventos(http.post("/api/preguntar/vivo", json={"pregunta": "chapa 316"}))[-1]
    assert final == {"tipo": "error", "estado": 502, "detalle": "Sin servicio."}


# --- Adjuntos ------------------------------------------------------------------------

PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"


def test_se_puede_preguntar_solo_con_un_adjunto_y_el_historial_no_guarda_el_archivo():
    modelo = ModeloGuionizado(dice("Es un pedido de chapa."))
    http = cliente_http(modelo=modelo)
    entrar(http)
    r = http.post("/api/preguntar", json={"adjuntos": [{"nombre": "pedido.png", "media_type": "image/png", "datos": PNG_B64}]})
    assert r.status_code == 200 and r.json()["texto"] == "Es un pedido de chapa."
    assert modelo.mensajes_recibidos[0][0]["adjuntos"][0]["datos"] == PNG_B64
    conversacion = http.get(f"/api/conversaciones/{r.json()['conversacion']}").json()
    assert conversacion["turnos"][0]["pregunta"] == "📎 pedido.png"
    assert PNG_B64 not in str(http.get("/api/conversaciones").json()) + str(conversacion)


@pytest.mark.parametrize("cuerpo", [
    {"pregunta": "  "},                                                                    # nada que responder
    {"adjuntos": [{"media_type": "application/zip", "datos": PNG_B64}]},                 # tipo no admitido
    {"adjuntos": [{"media_type": "image/png", "datos": "esto no es base64!"}]},          # mal codificado
])
def test_adjuntos_o_preguntas_no_validos_se_rechazan(cuerpo):
    http = cliente_http()
    entrar(http)
    assert http.post("/api/preguntar", json=cuerpo).status_code == 422


def test_el_adjunto_sigue_disponible_en_las_preguntas_siguientes_aunque_se_reconstruya():
    modelo = ModeloGuionizado(dice("Es un pedido."), dice("Lo vuelvo a leer."), dice("Otra vez."))
    almacen = AlmacenApp(":memory:")
    app = crear_app(Asistente(modelo, inventario()), almacen, perfil_por_defecto="comercial")
    a = TestClient(app)
    entrar(a)
    r = a.post("/api/preguntar", json={"adjuntos": [{"nombre": "p.png", "media_type": "image/png", "datos": PNG_B64}]}).json()
    a.post("/api/preguntar", json={"pregunta": "vuelve a leer el documento", "conversacion": r["conversacion"]})
    # En la misma sesion, el segundo turno ve la imagen del primero.
    assert modelo.mensajes_recibidos[1][0]["adjuntos"][0]["datos"] == PNG_B64
    # Otro navegador (otra sesion) reconstruye la conversacion desde el historial: tambien la ve.
    b = TestClient(app)
    entrar(b)
    b.post("/api/preguntar", json={"pregunta": "¿y ahora?", "conversacion": r["conversacion"]})
    assert modelo.mensajes_recibidos[2][0]["adjuntos"][0]["datos"] == PNG_B64
    # Pero al navegador no se le devuelve el archivo.
    assert PNG_B64 not in str(b.get(f"/api/conversaciones/{r['conversacion']}").json())


def test_una_base_antigua_sin_columna_de_adjuntos_se_actualiza(tmp_path):
    ruta = tmp_path / "app.db"
    con = sqlite3.connect(ruta)
    con.execute("CREATE TABLE turnos (id INTEGER PRIMARY KEY, conversacion_id INTEGER, pregunta TEXT, respuesta TEXT, creado TEXT)")
    con.commit()
    con.close()
    AlmacenApp(ruta)
    assert "adjuntos" in {f[1] for f in sqlite3.connect(ruta).execute("PRAGMA table_info(turnos)")}


# --- Cuotas por perfil (T2) ---------------------------------------------------------

def app_con_cuota(*guion, modelo=None, perfil=None, dia=None, **limites):
    """App con el limite inyectado y el dia controlado por el test (dia["hoy"])."""
    dia = dia if dia is not None else {"hoy": "2026-11-26"}
    modelo = modelo or ModeloGuionizado(*guion)
    app = crear_app(Asistente(modelo, inventario()), AlmacenApp(":memory:"), perfil_por_defecto=perfil,
                    limites={"visitante": 5, "cliente": None} | limites, hoy=lambda: dia["hoy"])
    return TestClient(app), dia


def consulta(http, texto="chapa 316"):
    return http.post("/api/preguntar", json={"pregunta": texto})


def test_la_sexta_consulta_de_un_visitante_da_402_y_no_llama_al_modelo():
    modelo = ModeloGuionizado(*[dice("ok")] * 5)
    http, _ = app_con_cuota(modelo=modelo)
    restantes = [consulta(http).json()["consultas_restantes"] for _ in range(5)]
    assert restantes == [4, 3, 2, 1, 0]
    r = consulta(http)
    assert r.status_code == 402
    assert r.json()["detail"]["motivo"] == "limite" and r.json()["detail"]["consultas_restantes"] == 0
    assert r.json()["detail"]["mensaje"]
    assert len(modelo.mensajes_recibidos) == 5
    # En vivo, el 402 llega antes de abrir el stream.
    assert http.post("/api/preguntar/vivo", json={"pregunta": "chapa 316"}).status_code == 402


def test_un_saludo_con_el_limite_agotado_responde_y_no_cuenta():
    http, _ = app_con_cuota(dice("ok"), visitante=1)
    assert consulta(http).status_code == 200
    assert consulta(http).status_code == 402
    r = consulta(http, "Hola, gracias")
    assert r.status_code == 200 and r.json()["consultas_restantes"] == 0
    assert http.get("/api/yo").json()["consultas_restantes"] == 0
    assert http.post("/api/preguntar/vivo", json={"pregunta": "hola"}).status_code == 200


def test_una_respuesta_fallida_no_suma():
    class FallaUnaVez(ModeloGuionizado):
        def completar(self, sistema, mensajes, herramientas):
            if not getattr(self, "fallado", False):
                self.fallado = True
                raise ErrorProveedor("caido")
            return super().completar(sistema, mensajes, herramientas)

    http, _ = app_con_cuota(modelo=FallaUnaVez(dice("ahora si")))
    assert consulta(http).status_code == 502
    assert http.get("/api/yo").json()["consultas_restantes"] == 5
    assert consulta(http).json()["consultas_restantes"] == 4


def test_consultas_restantes_baja_en_yo():
    http, _ = app_con_cuota(dice("ok"))
    assert http.get("/api/yo").json()["consultas_restantes"] == 5
    consulta(http)
    assert http.get("/api/yo").json()["consultas_restantes"] == 4


def test_el_comercial_no_tiene_limite_y_el_cliente_segun_config():
    http, _ = app_con_cuota(dice("a"), dice("b"), perfil="comercial", visitante=1)
    assert http.get("/api/yo").json()["consultas_restantes"] is None
    assert [consulta(http).json()["consultas_restantes"] for _ in range(2)] == [None, None]
    http, _ = app_con_cuota(dice("a"), perfil="cliente")
    assert http.get("/api/yo").json()["consultas_restantes"] is None
    http, _ = app_con_cuota(dice("a"), perfil="cliente", cliente=1)
    assert consulta(http).json()["consultas_restantes"] == 0


def test_otro_dia_reinicia_el_contador():
    http, dia = app_con_cuota(dice("a"), dice("b"), visitante=1)
    consulta(http)
    assert consulta(http).status_code == 402
    dia["hoy"] = "2026-11-27"
    assert http.get("/api/yo").json()["consultas_restantes"] == 1
    assert consulta(http).status_code == 200


def test_el_evento_final_del_stream_lleva_las_consultas_restantes():
    http, _ = app_con_cuota(dice("ok"))
    lineas = http.post("/api/preguntar/vivo", json={"pregunta": "chapa 316"}).text.splitlines()
    final = next(e for e in map(json.loads, lineas) if e["tipo"] == "respuesta")
    assert final["datos"]["consultas_restantes"] == 4


def test_comprobar_avisos_no_devuelve_avisos_ajenos_a_un_visitante():
    almacen = AlmacenApp(":memory:")
    app = crear_app(Asistente(ModeloGuionizado(), inventario()), almacen)
    a, b = TestClient(app), TestClient(app)
    ua, _ub = a.get("/api/yo").json()["usuario"], b.get("/api/yo").json()["usuario"]
    criterios = {"grado": "430", "formato": "fleje", "acabado": "BA"}   # hay stock: se cumple
    propio, ajeno = almacen.crear_aviso(ua, criterios), almacen.crear_aviso("otro", criterios)
    assert a.post("/api/avisos/comprobar").json() == {"cumplidos": [propio]}
    assert almacen.avisos(pendientes=True) == []   # se comprobaron y notificaron todos
    assert almacen.notificaciones("otro", "visitante")[0]["titulo"] == "Vuelve a haber stock"
    assert ajeno not in b.post("/api/avisos/comprobar").json()["cumplidos"]


def test_el_comercial_ve_todos_los_cumplidos_al_comprobar():
    almacen = AlmacenApp(":memory:")
    criterios = {"grado": "430", "formato": "fleje", "acabado": "BA"}
    ids = {almacen.crear_aviso("x", criterios), almacen.crear_aviso("y", criterios)}
    app = crear_app(Asistente(ModeloGuionizado(), inventario()), almacen, perfil_por_defecto="comercial")
    assert set(TestClient(app).post("/api/avisos/comprobar").json()["cumplidos"]) == ids


def test_un_error_inesperado_solo_se_detalla_al_comercial():
    class Revienta(ModeloGuionizado):
        def completar(self, sistema, mensajes, herramientas):
            raise KeyError("secreto-interno")

    for perfil, ve_detalle in (("visitante", False), ("comercial", True)):
        http = cliente_http(modelo=Revienta(), perfil=perfil)
        r = consulta(http)
        assert r.status_code == 500
        assert ("secreto-interno" in r.json()["detail"]) is ve_detalle


def test_una_conversacion_ajena_en_preguntar_da_404():
    a, b = dos_navegadores(dice("ok"), dice("no debe llegar"))
    conv = consulta(a).json()["conversacion"]
    r = b.post("/api/preguntar", json={"pregunta": "chapa 316", "conversacion": conv})
    assert r.status_code == 404
    assert b.get("/api/yo").json()["consultas_restantes"] == config.LIMITE_VISITANTE_DIA   # el 404 no gasta consulta


# --- Cuentas, registro y contactos (T3) ---------------------------------------------

REGISTRO = {"nombre": "Ana Ruiz", "empresa": "Aceros Ruiz", "correo": "Ana@Ruiz.es",
            "telefono": "600111222", "clave": "clave-segura-1"}


def registrar(http, **cambios):
    return http.post("/api/registro", json=REGISTRO | cambios)


def test_el_registro_crea_un_cliente_y_la_sesion_pasa_a_ser_suya():
    http, _ = app_con_cuota(dice("ok"), visitante=1)
    anterior = http.get("/api/yo").json()
    assert anterior["rol"] == "visitante"
    conv = consulta(http).json()["conversacion"]
    cookie_vieja = http.cookies.get("sesion")
    assert consulta(http).status_code == 402

    r = registrar(http)
    assert r.status_code == 200, r.text
    nuevo = http.get("/api/yo").json()
    assert nuevo["rol"] == "cliente" and nuevo["usuario"] != anterior["usuario"]
    assert not nuevo["usuario"].startswith("anon-")
    assert nuevo["consultas_restantes"] is None
    assert http.cookies.get("sesion") not in (None, cookie_vieja)
    # El historial del visitante pasa al cliente.
    assert [c["id"] for c in http.get("/api/conversaciones").json()] == [conv]
    # Y la cookie vieja ya no sirve para entrar como ese cliente.
    otro = TestClient(http.app)
    otro.cookies.set("sesion", cookie_vieja)
    assert otro.get("/api/yo").json()["rol"] == "visitante"


def test_correo_repetido_da_409_y_un_cliente_no_se_registra_de_nuevo():
    http, _ = app_con_cuota()
    assert registrar(http).status_code == 200
    assert registrar(http, correo="otra@x.es").status_code == 409   # ya es cliente
    otro = TestClient(http.app)
    assert registrar(otro, correo="ana@ruiz.es").status_code == 409
    assert registrar(otro, correo="malo", nombre="X").status_code == 422
    assert registrar(otro, correo="b@x.es", clave="corta").status_code == 422


def test_la_clave_no_se_guarda_en_claro():
    almacen = AlmacenApp(":memory:")
    app = crear_app(Asistente(ModeloGuionizado(), inventario()), almacen, limites={"visitante": 5, "cliente": None})
    http = TestClient(app)
    r = registrar(http)
    assert r.status_code == 200
    assert not ({"clave", "clave_hash", "sal"} & _claves(r.json()))
    fila = dict(almacen._con.execute("SELECT * FROM cuentas").fetchone())
    assert fila["correo"] == "ana@ruiz.es" and fila["rol"] == "cliente"
    assert REGISTRO["clave"] not in json.dumps({k: str(v) for k, v in fila.items()})
    assert almacen.comprobar_clave("ANA@ruiz.es", REGISTRO["clave"])["nombre"] == "Ana Ruiz"
    assert almacen.comprobar_clave("ana@ruiz.es", "otra-clave-mala") is None
    assert almacen.comprobar_clave("nadie@x.es", REGISTRO["clave"]) is None
    assert not ({"clave_hash", "sal"} & set(almacen.cuenta("ana@ruiz.es")))
    # El registro deja un contacto pendiente para los comerciales.
    assert [c["motivo"] for c in almacen.contactos(pendientes=True)] == ["registro"]


def app_con_almacen(*guion, **limites):
    almacen = AlmacenApp(":memory:")
    app = crear_app(Asistente(ModeloGuionizado(*guion), inventario()), almacen,
                    limites={"visitante": 5, "cliente": None} | limites, hoy=lambda: "2026-11-26")
    return TestClient(app), almacen


def test_contacto_de_precio_guarda_los_bultos_citados_y_el_resumen():
    http, almacen = app_con_almacen(*guion_430())
    conv = consulta(http, "fleje 430 BA").json()["conversacion"]
    r = http.post("/api/contacto", json={"motivo": "precio", "nombre": "Luis", "telefono": "611",
                                         "bultos": [FLEJE_430_BA], "conversacion_id": conv})
    assert r.status_code == 200, r.text
    c = almacen.contactos()[0]
    assert c["motivo"] == "precio" and c["bultos"] == [FLEJE_430_BA] and not c["atendido"]
    assert "fleje 430 BA" in c["resumen"] and c["telefono"] == "611"
    assert not any("precio" in k and k != "motivo" for k in c)
    almacen.marcar_atendido(c["id"])
    assert almacen.contactos(pendientes=True) == [] and almacen.contactos()[0]["atendido"]


def test_contacto_con_bultos_inexistentes_o_no_citados_da_422():
    http, _ = app_con_almacen(*guion_430())
    conv = consulta(http, "fleje 430 BA").json()["conversacion"]
    base = {"motivo": "precio", "nombre": "Luis", "correo": "l@x.es", "conversacion_id": conv}
    r = http.post("/api/contacto", json=base | {"bultos": [FLEJE_430_BA, "NO-EXISTE"]})
    assert r.status_code == 422 and r.json()["detail"]["validos"] == [FLEJE_430_BA]
    # Existe en el inventario pero la conversacion no lo cito.
    r = http.post("/api/contacto", json=base | {"bultos": [CHAPA_316L_2B]})
    assert r.status_code == 422 and r.json()["detail"]["validos"] == []
    # Sin conversacion_id vale la abierta en la sesion: lo mostrado pasa, lo demas no.
    sin_conv = {k: v for k, v in base.items() if k != "conversacion_id"}
    assert http.post("/api/contacto", json=sin_conv | {"bultos": [FLEJE_430_BA]}).status_code == 200
    assert http.post("/api/contacto", json=sin_conv | {"bultos": [CHAPA_316L_2B]}).status_code == 422
    assert http.post("/api/contacto", json=sin_conv | {"bultos": ["NO-EXISTE"]}).status_code == 422
    # Sin ninguna conversacion, los bultos no se aceptan (nunca se mostraron).
    sin_nada, _ = app_con_almacen()
    assert sin_nada.post("/api/contacto", json=sin_conv | {"bultos": [FLEJE_430_BA]}).status_code == 422
    assert sin_nada.post("/api/contacto", json=sin_conv).status_code == 200
    # Hace falta algun dato de contacto, y el motivo es uno de la lista.
    assert http.post("/api/contacto", json={"motivo": "llamada", "nombre": "Luis"}).status_code == 422
    assert http.post("/api/contacto", json=sin_conv | {"motivo": "otro"}).status_code == 422


def test_el_contacto_funciona_con_el_limite_agotado_y_no_consume():
    http, almacen = app_con_almacen(dice("ok"), visitante=1)
    consulta(http)
    assert consulta(http).status_code == 402
    r = http.post("/api/contacto", json={"motivo": "llamada", "nombre": "Luis", "telefono": "611"})
    assert r.status_code == 200
    assert http.get("/api/yo").json()["consultas_restantes"] == 0
    assert almacen.contactos()[0]["motivo"] == "llamada"


def test_un_cliente_contacta_con_los_datos_de_su_cuenta_y_el_comercial_no_puede():
    http, almacen = app_con_almacen()
    registrar(http)
    assert http.post("/api/contacto", json={"motivo": "llamada"}).status_code == 200
    c = almacen.contactos()[0]
    assert (c["nombre"], c["correo"], c["telefono"]) == ("Ana Ruiz", "ana@ruiz.es", "600111222")
    comercial = cliente_http(perfil="comercial")
    assert comercial.post("/api/contacto", json={"motivo": "llamada", "nombre": "X", "telefono": "1"}).status_code == 403
    assert comercial.post("/api/registro", json=REGISTRO).status_code == 403


# --- Inicio de sesion del comercial y alta de clientes (T4) ---------------------------

DEMO = [("ana@ejemplo.com", "clave-demo-ana", "Ana Ejemplo")]


def app_con_comercial(*guion, almacen=None):
    almacen = almacen or AlmacenApp(":memory:")
    app = crear_app(Asistente(ModeloGuionizado(*guion), inventario()), almacen,
                    limites={"visitante": 5, "cliente": None}, comerciales=DEMO)
    return TestClient(app), almacen


def entrar_comercial(http):
    return http.post("/api/entrar", json={"correo": "Ana@Ejemplo.com", "clave": "clave-demo-ana"})


def alta(http, **cambios):
    datos = {"nombre": "Pepe Gil", "empresa": "Gil SL", "correo": "pepe@gil.es", "telefono": "611"}
    return http.post("/api/clientes", json=datos | cambios)


def test_sin_sesion_de_comercial_las_rutas_de_comercial_dan_403():
    http, almacen = app_con_comercial()
    almacen.crear_contacto("llamada", "X", "anon-1", correo="x@x.es")
    cliente = TestClient(http.app)
    assert registrar(cliente).status_code == 200
    for c in (http, cliente):   # visitante y cliente
        assert c.get("/api/contactos").status_code == 403
        assert c.post("/api/contactos/1/atendido").status_code == 403
        assert alta(c).status_code == 403
    assert almacen.contactos(pendientes=True)[0]["atendido"] is False


def test_el_comercial_demo_entra_con_otra_cookie_y_sin_limite():
    modelo = ModeloGuionizado(*[dice("ok")] * 7)
    almacen = AlmacenApp(":memory:")
    http = TestClient(crear_app(Asistente(modelo, inventario()), almacen, limites={"visitante": 1, "cliente": None},
                                comerciales=DEMO))
    assert http.get("/api/yo").json()["rol"] == "visitante"
    cookie_vieja = http.cookies.get("sesion")
    r = entrar_comercial(http)
    assert r.status_code == 200, r.text
    yo = http.get("/api/yo").json()
    assert yo["rol"] == "comercial" and yo["ve_razonamiento"] and yo["consultas_restantes"] is None
    assert yo["nombre"] == "Ana Ejemplo" and yo["correo"] == "ana@ejemplo.com" and r.json() == yo
    assert http.cookies.get("sesion") not in (None, cookie_vieja)
    assert all(consulta(http).status_code == 200 for _ in range(3))   # visitante tenia 1
    # La cookie vieja ya no vale (fijacion de sesion).
    viejo = TestClient(http.app)
    viejo.cookies.set("sesion", cookie_vieja)
    assert viejo.get("/api/yo").json()["rol"] == "visitante"
    # Sembrar de nuevo es idempotente y una clave cambiada en el entorno se actualiza.
    crear_app(Asistente(ModeloGuionizado(), inventario()), almacen, comerciales=DEMO)
    crear_app(Asistente(ModeloGuionizado(), inventario()), almacen,
              comerciales=[("ana@ejemplo.com", "clave-nueva-1", "Ana Ejemplo")])
    assert almacen._con.execute("SELECT COUNT(*) FROM cuentas").fetchone()[0] == 1
    assert almacen.comprobar_clave("ana@ejemplo.com", "clave-demo-ana") is None
    assert almacen.comprobar_clave("ana@ejemplo.com", "clave-nueva-1")["rol"] == "comercial"


def test_clave_mala_y_correo_desconocido_dan_el_mismo_401():
    http, _ = app_con_comercial()
    mala = http.post("/api/entrar", json={"correo": "ana@ejemplo.com", "clave": "x"})
    nadie = http.post("/api/entrar", json={"correo": "nadie@x.es", "clave": "x"})
    assert mala.status_code == nadie.status_code == 401 and mala.json() == nadie.json()
    assert http.get("/api/yo").json()["rol"] == "visitante"


def test_bloqueo_por_fallos_frena_tambien_la_clave_buena_y_decae_con_el_tiempo():
    # Si la clave buena entrara durante el bloqueo, probar claves sin parar acabaria funcionando.
    t = {"ahora": 1000.0}
    app = crear_app(Asistente(ModeloGuionizado(), inventario()), AlmacenApp(":memory:"), comerciales=DEMO,
                    reloj=lambda: t["ahora"])
    http = TestClient(app)
    mala = {"correo": "ana@ejemplo.com", "clave": "x"}
    for _ in range(5):
        assert http.post("/api/entrar", json=mala).status_code == 401
    assert http.post("/api/entrar", json=mala).status_code == 429
    assert entrar_comercial(http).status_code == 429   # durante el bloqueo, tampoco la buena
    t["ahora"] += 301
    assert entrar_comercial(http).status_code == 200   # pasado el tiempo, entra
    # El acierto reinicia el contador: vuelven a hacer falta 5 fallos para bloquear.
    for _ in range(4):
        assert http.post("/api/entrar", json=mala).status_code == 401
    assert entrar_comercial(http).status_code == 200


def test_modo_libre_chat_abierto_sin_cuotas_ni_datos_personales():
    """ACCESO=libre (demo): todos al chat comun, sin limite ni login; nada pide ni enseña datos personales."""
    modelo = ModeloGuionizado(*[dice(f"Respuesta {i}.") for i in range(7)])
    app = crear_app(Asistente(modelo, inventario()), AlmacenApp(":memory:"), comerciales=DEMO, acceso="libre",
                    limites={"visitante": 1, "cliente": 1})
    a, b = TestClient(app), TestClient(app)
    yo = a.get("/api/yo").json()
    assert yo["acceso"] == "libre" and yo["consultas_restantes"] is None and yo["ve_razonamiento"]
    for i in range(6):   # muy por encima de cualquier limite: no hay cuota
        assert a.post("/api/preguntar", json={"pregunta": f"chapa 304 numero {i}"}).status_code == 200
    assert b.get("/api/conversaciones").json()   # historial comun del equipo, como antes del login
    for ruta, cuerpo in [("/api/registro", {"nombre": "x", "correo": "x@x.es", "clave": "12345678"}),
                         ("/api/entrar", {"correo": "ana@ejemplo.com", "clave": "una-clave"}),
                         ("/api/contacto", {"motivo": "llamada", "nombre": "x", "telefono": "600"}),
                         ("/api/clientes", {"nombre": "x", "correo": "x@x.es"})]:
        assert a.post(ruta, json=cuerpo).status_code == 403, ruta
    assert a.get("/api/contactos").status_code == 403


def test_acceso_desconocido_no_arranca():
    with pytest.raises(ValueError, match="ACCESO"):
        crear_app(Asistente(ModeloGuionizado(), inventario()), AlmacenApp(":memory:"), acceso="abierto")

def test_salir_y_entrar_en_paralelo_no_dan_500():
    http, _ = app_con_comercial()
    token = http.cookies.get("sesion") or (http.get("/api/yo") and http.cookies.get("sesion"))
    http.post("/api/salir")   # cierra el token que otra pestana aun usa
    otra = TestClient(http.app)
    otra.cookies.set("sesion", token)
    assert entrar_comercial(otra).status_code == 200
    from servidor.api import Sesion, Sesiones
    sesiones = Sesiones(roles.VISITANTE)
    nuevo = sesiones.rotar(None, Sesion())   # token inexistente: no revienta
    assert sesiones.obtener(nuevo) is not None


def test_el_comercial_da_de_alta_un_cliente_que_entra_con_la_clave_temporal():
    http, almacen = app_con_comercial()
    assert entrar_comercial(http).status_code == 200
    r = alta(http)
    assert r.status_code == 200, r.text
    clave = r.json()["clave_temporal"]
    assert r.json()["cuenta"]["correo"] == "pepe@gil.es" and r.json()["cuenta"]["rol"] == "cliente"
    assert not ({"clave_hash", "sal"} & _claves(r.json()))
    assert alta(http).status_code == 409   # correo repetido
    fila = dict(almacen._con.execute("SELECT * FROM cuentas WHERE correo = 'pepe@gil.es'").fetchone())
    assert fila["creada_por"] == "ana@ejemplo.com"
    assert clave not in json.dumps({k: str(v) for k, v in fila.items()})

    cliente = TestClient(http.app)
    r = cliente.post("/api/entrar", json={"correo": "pepe@gil.es", "clave": clave})
    assert r.status_code == 200 and r.json()["rol"] == "cliente" and r.json()["nombre"] == "Pepe Gil"
    assert not r.json()["ve_razonamiento"]
    assert cliente.get("/api/contactos").status_code == 403


def test_al_entrar_el_cliente_conserva_el_historial_anonimo_y_el_comercial_no():
    http, almacen = app_con_comercial(dice("ok"), dice("ok"))
    entrar_comercial(http)
    clave = alta(http).json()["clave_temporal"]
    for nombre, correo, clave_ in (("cliente", "pepe@gil.es", clave), ("comercial", "ana@ejemplo.com", "clave-demo-ana")):
        c = TestClient(http.app)
        conv = consulta(c).json()["conversacion"]
        assert c.post("/api/entrar", json={"correo": correo, "clave": clave_}).json()["rol"] == nombre
        ids = [x["id"] for x in c.get("/api/conversaciones").json()]
        assert (conv in ids) == (nombre == "cliente")


def test_salir_deja_un_visitante_nuevo():
    http, _ = app_con_comercial()
    entrar_comercial(http)
    comercial = http.get("/api/yo").json()
    cookie = http.cookies.get("sesion")
    r = http.post("/api/salir")
    assert r.status_code == 200
    yo = http.get("/api/yo").json()
    assert yo["rol"] == "visitante" and yo["usuario"].startswith("anon-") and yo["usuario"] != comercial["usuario"]
    assert yo["correo"] is None and http.cookies.get("sesion") != cookie
    assert http.get("/api/contactos").status_code == 403
    viejo = TestClient(http.app)
    viejo.cookies.set("sesion", cookie)   # el token anterior no resucita al comercial
    assert viejo.get("/api/yo").json()["rol"] == "visitante"


def test_el_comercial_ve_los_contactos_y_los_marca_atendidos():
    http, almacen = app_con_comercial()
    a, b = (almacen.crear_contacto("llamada", n, "anon-1", correo="x@x.es") for n in ("A", "B"))
    entrar_comercial(http)
    assert [c["id"] for c in http.get("/api/contactos").json()] == [b, a]
    assert http.post(f"/api/contactos/{a}/atendido").json() == {"ok": True}
    assert [c["id"] for c in http.get("/api/contactos", params={"pendientes": "true"}).json()] == [b]
    assert http.post("/api/contactos/999/atendido").status_code == 404


def test_limite_visitante_cero_bloquea_la_primera_consulta():
    http, _ = app_con_cuota(dice("ok"), visitante=0)
    assert http.get("/api/yo").json()["consultas_restantes"] == 0
    assert consulta(http).status_code == 402


def test_config_limite_cero_es_cero_y_vacio_es_dos():
    import subprocess
    import sys
    import os
    def leer(valor):
        env = {**os.environ, "LIMITE_VISITANTE_DIA": valor}
        return subprocess.run([sys.executable, "-c", "from asistente import config; print(config.LIMITE_VISITANTE_DIA)"],
                              capture_output=True, text=True, env=env, cwd=str(config.RAIZ)).stdout.strip()
    assert (leer("0"), leer(""), leer("7")) == ("0", "2", "7")  # a la segunda consulta se pide el contacto
    assert config.parsear_comerciales("A@x.es:k1:Ana B; roto ;b@x.es:k2:Luis: Jr") == [
        ("a@x.es", "k1", "Ana B"), ("b@x.es", "k2", "Luis: Jr")]


def test_el_registro_deja_el_contacto_a_nombre_del_usuario_nuevo():
    http, almacen = app_con_almacen()
    nuevo = registrar(http).json()["usuario"]
    assert [c["usuario"] for c in almacen.contactos()] == [nuevo]


def test_registro_con_correo_repetido_no_deja_contacto_ni_toca_el_historial():
    http, almacen = app_con_almacen(dice("ok"))
    assert registrar(TestClient(http.app)).status_code == 200
    antes = len(almacen.contactos())
    conv = consulta(http).json()["conversacion"]
    assert registrar(http).status_code == 409
    assert len(almacen.contactos()) == antes
    assert [c["id"] for c in http.get("/api/conversaciones").json()] == [conv]
    assert http.get("/api/yo").json()["rol"] == "visitante"


def test_los_422_no_devuelven_lo_enviado_y_menos_la_clave():
    http, _ = app_con_comercial()
    entrar_comercial(http)   # /api/clientes exige comercial; la validacion se evalua antes en las otras
    clave = "clave-secreta-visible"
    for ruta, cuerpo in (("/api/registro", REGISTRO | {"correo": "malo", "clave": clave}),
                         ("/api/entrar", {"clave": clave}),
                         ("/api/clientes", {"nombre": "", "correo": clave})):
        r = http.post(ruta, json=cuerpo)
        assert r.status_code == 422 and clave not in r.text and "input" not in _claves(r.json())


def test_los_formularios_con_datos_personales_llevan_aviso_de_privacidad():
    js = cliente_http().get("/app.js").text
    assert "AVISO_PRIVACIDAD" in js
    # Registro, llamada, precio, alta de cliente y "Hablar con un comercial" de la ayuda;
    # el de iniciar sesion no pide datos nuevos.
    assert js.count("{privacidad: true}") == 5


def test_la_pwa_trae_el_boton_de_ayuda_con_el_contacto():
    # Datos de contacto de ejemplo: en la version publica no van los de ninguna empresa real.
    pagina = cliente_http().get("/").text
    assert 'id="btn-ayuda"' in pagina and 'id="panel-ayuda"' in pagina
    assert "tel:+34900000000" in pagina and "mailto:soporte@example.com" in pagina
    assert "acerinox.com" not in pagina


def test_cuenta_demo_del_equipo_por_defecto():
    from asistente.config import comerciales_de_demo
    demo = [("comercial@demo", "comercial", "Comercial Demo")]
    assert comerciales_de_demo(None) == demo and comerciales_de_demo("") == demo   # sin tocar el .env
    assert comerciales_de_demo("ninguno") == []                                     # se puede quitar
    assert comerciales_de_demo("ana@x.es:otra-clave:Ana") == [("ana@x.es", "otra-clave", "Ana")]
    http = TestClient(crear_app(Asistente(ModeloGuionizado(), inventario()), AlmacenApp(":memory:"),
                                comerciales=comerciales_de_demo(None)))
    r = http.post("/api/entrar", json={"correo": "comercial@demo", "clave": "comercial"})
    assert r.status_code == 200 and r.json()["rol"] == "comercial"


def test_pwa_registro_a_mano_y_chat_pegado_abajo():
    js = cliente_http().get("/app.js").text
    # Con las consultas agotadas, el registro queda junto a la caja (no solo en la tarjeta del chat).
    assert "Registrarse para seguir" in js and "function abrirRegistro" in js
    # Lo que crece tras pintar la respuesta (sello, tarjetas) no queda cortado bajo la caja.
    assert "new ResizeObserver" in js and "vigilaAltura.observe(fila)" in js


def test_pwa_avisos_con_nombre_segun_perfil():
    # «Demanda sin stock» es jerga interna: solo la ve el comercial; visitante y cliente ven «Mis avisos».
    js = cliente_http().get("/app.js").text
    assert '"Mis avisos"' in js and '"Demanda sin stock"' in js and "Sus avisos de reposición" in js
