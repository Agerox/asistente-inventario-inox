"""Tests de la evaluacion (eval/evaluar.py y eval/preguntas.yaml), sin LLM ni red.

Dos tipos:
  - La logica de las comprobaciones y las metricas, con el Excel de prueba de conftest.py.
  - La coherencia de preguntas.yaml con el INVENTARIO REAL: cada caso tiene una respuesta
    correcta posible. Se omiten si los datos reales no estan en DATOS_DIR.
"""

import json

import pytest
from conftest import excel, fichas_prueba
from test_transformaciones import FILAS_WORD

from asistente import config, dominio, herramientas
from asistente.agente import Asistente
from asistente.datos_reto import InventarioReto
from eval import evaluar
from test_asistente import BUSCAR_304L, CHAPA_304L_A, CHAPA_304L_B, CHAPA_316L_2B, INVENTADO, ModeloGuionizado, dice, pide

CATEGORIAS = {"directa", "coloquial", "uso", "transformacion", "imposible", "ambigua", "cantidad", "sin_datos",
              "correo", "ingles"}


@pytest.fixture(scope="module")
def casos():
    return {c["id"]: c for c in evaluar.cargar_casos()}


@pytest.fixture(scope="module")
def inv_real():
    """El inventario real (sin indice vectorial ni red). Si no esta, los tests de coherencia se omiten."""
    if not any(config.DATOS_DIR.glob("*.xlsx")) if config.DATOS_DIR.is_dir() else True:
        pytest.skip(f"No están los datos reales en {config.DATOS_DIR}")
    return InventarioReto(config.DATOS_DIR)


@pytest.fixture(scope="module")
def bultos_reales(inv_real):
    return inv_real.buscar()


def responder(inv, caso, *guion):
    return Asistente(ModeloGuionizado(*guion), inv).responder(caso["pregunta"])


def condiciones(espera: dict) -> list[dict]:
    """Todas las condiciones sobre bultos que usa un caso."""
    todos = espera.get("todos", [])
    return (todos if isinstance(todos, list) else [todos]) + espera.get("alguno", []) + \
        ([espera["primero"]] if "primero" in espera else [])


def candidatos(espera: dict, bultos: list[dict]) -> list[dict]:
    """Bultos que la comprobacion `todos` del caso deja citar."""
    todos = espera.get("todos", {})
    todos = todos if isinstance(todos, list) else [todos]
    return [b for b in bultos if any(evaluar.cumple(b, c) for c in todos)]


# --- Comprobaciones ---------------------------------------------------------------

def test_condicion_valor_lista_y_rango():
    bulto = {"grado": "304", "formato": "chapa", "espesor_mm": 3.0}
    assert evaluar.cumple(bulto, {"grado": "304", "formato": ["chapa", "bobina"]})
    assert evaluar.cumple(bulto, {"grado": 304})  # un grado sin comillas en el YAML llega como numero
    assert evaluar.cumple(bulto, {"espesor_mm": {"min": 3, "max": 3.2}})
    assert not evaluar.cumple(bulto, {"espesor_mm": {"min": 3.1}})
    assert not evaluar.cumple(bulto, {"grado": ["316", "316L"]})


def test_un_grado_doble_cumple_por_cualquiera_de_sus_partes():
    doble = {"grado": "304L/304"}
    assert evaluar.cumple(doble, {"grado": "304"}) and evaluar.cumple(doble, {"grado": "304L"})
    assert not evaluar.cumple(doble, {"grado": "316L"})


def test_caso_bien_resuelto_pasa(inv, casos):
    caso = casos["dir-01"]
    r = responder(inv, caso, pide("buscar_stock", **BUSCAR_304L, ancho_min=1500, largo_min=3000),
                  dice(f"Te propongo {CHAPA_304L_A} y {CHAPA_304L_B}: 304L 2B 2 x 1500 x 3000."))
    assert evaluar.comprobar(caso["espera"], r) == []


def test_caso_mal_resuelto_falla_con_motivo_legible(inv, casos):
    # El modelo ofrece 316L a quien pidio 304L.
    caso = casos["dir-01"]
    r = responder(inv, caso, pide("buscar_stock", grado="316L", formato="chapa"), dice(f"Te propongo {CHAPA_316L_2B}."))
    texto = "\n".join(evaluar.comprobar(caso["espera"], r))
    assert f"primero: el primer producto citado es {CHAPA_316L_2B} (316L chapa 2B" in texto
    assert f"todos: cita productos que no debía: {CHAPA_316L_2B}" in texto


def test_respuesta_sustituida_por_el_verificador_falla(inv, casos):
    caso = casos["dir-01"]
    r = responder(inv, caso, pide("buscar_stock", **BUSCAR_304L), dice(f"Te recomiendo {INVENTADO}."),
                  dice(f"Insisto: {INVENTADO}."))
    assert "verificada: el verificador sustituyó la respuesta del modelo por el texto seguro" in \
        evaluar.comprobar(caso["espera"], r)


def test_pregunta_ambigua(inv, casos):
    caso = casos["amb-01"]
    r = responder(inv, caso, dice("Para afinar la búsqueda:\n¿Qué grado, formato y espesor necesita?"))
    assert evaluar.comprobar(caso["espera"], r) == []
    # Recomendar en vez de preguntar falla por las dos comprobaciones.
    r = responder(inv, caso, pide("buscar_stock", **BUSCAR_304L), dice(f"Te ofrezco {CHAPA_304L_A}."))
    motivos = evaluar.comprobar(caso["espera"], r)
    assert [m.split(":")[0] for m in motivos] == ["num_productos", "termina_en_pregunta"]


def test_stock_total(inv, casos):
    # En el Excel de prueba solo hay 2.100 kg de esa chapa: no cubren las 3 t de can-01.
    caso = casos["can-01"]
    r = responder(inv, caso, pide("buscar_stock", **BUSCAR_304L), dice(f"{CHAPA_304L_A} y {CHAPA_304L_B}."))
    assert any("suman 2100 kg y hacían falta 3000 kg" in m for m in evaluar.comprobar(caso["espera"], r))


def test_rutas_de_transformacion():
    inv = InventarioReto(contenido=excel(FILAS_WORD), lista_fichas=fichas_prueba())
    caso = {"pregunta": "bobina 304L 2B de 2 mm", "espera": {"rutas": ["laminacion"]}}
    pedido = dict(grado="304L", formato="bobina", acabado="2B", espesor_mm=2, ancho_mm=1550)
    r = responder(inv, caso, pide("proponer_transformaciones", **pedido), dice("Lamina B-2 de 4 a 2 mm."))
    assert evaluar.comprobar(caso["espera"], r) == []
    r = responder(inv, caso, pide("proponer_transformaciones", **pedido), dice("Ofrece B-1, ya es de 2 mm."))
    assert "rutas: no cita ningún bulto con ruta laminacion (rutas citadas: exacto)" in evaluar.comprobar(caso["espera"], r)


def test_menciona_sin_tildes(inv):
    caso = {"pregunta": "x", "espera": {"menciona": ["almacén", "ubicación"]}}
    assert evaluar.comprobar(caso["espera"], responder(inv, caso, dice("El inventario no indica ALMACEN."))) == []
    assert evaluar.comprobar(caso["espera"], responder(inv, caso, dice("No lo sé."))) == [
        "menciona: no menciona almacén ni ubicación"]


def test_detectar_idioma():
    assert evaluar.detectar_idioma("Te recomiendo la chapa B-2371: hay 1.708 kg de 304L.") == "es"
    assert evaluar.detectar_idioma("I recommend B-2371: we have 1,708 kg of it in stock.") == "en"


# --- El YAML ----------------------------------------------------------------------

def test_el_yaml_se_carga_y_solo_usa_comprobaciones_que_existen(casos):
    assert len(casos) >= 30
    for caso in casos.values():
        assert set(caso["espera"]) <= set(evaluar.COMPROBACIONES)
        assert caso["espera"]["verificada"] is True  # viene de por_defecto
        assert len(caso["espera"]) > 1, f"{caso['id']} no comprueba nada propio"


def test_el_yaml_cubre_lo_que_valora_el_reto(casos):
    por_categoria: dict[str, int] = {}
    for caso in casos.values():
        por_categoria[caso["categoria"]] = por_categoria.get(caso["categoria"], 0) + 1
    assert set(por_categoria) == CATEGORIAS
    assert all(n >= 2 for n in por_categoria.values())


def test_cargar_rechaza_una_comprobacion_que_no_existe(tmp_path):
    ruta = tmp_path / "preguntas.yaml"
    ruta.write_text("casos:\n  - {id: x, categoria: directa, pregunta: hola, espera: {grado_correcto: 304}}\n")
    with pytest.raises(ValueError, match="grado_correcto"):
        evaluar.cargar_casos(ruta)


def test_lo_que_no_debe_recomendar_no_espera_bultos(casos):
    for caso in casos.values():
        espera = caso["espera"]
        if espera.get("num_productos") == {"max": 0}:
            assert not condiciones(espera), caso["id"]
        if caso["categoria"] == "ambigua":
            assert espera["termina_en_pregunta"] is True, caso["id"]


# --- Coherencia con el inventario real ----------------------------------------------

def test_las_condiciones_usan_valores_que_existen(inv_real, casos, bultos_reales):
    columnas = set(bultos_reales[0])
    nombres = {p for g in inv_real.valores("grado") for p in g.split("/")} | set(inv_real.catalogo().nombres())
    valores = {"grado": nombres, "formato": set(inv_real.valores("formato")),
               "acabado": set(inv_real.valores("acabado")), "temple": set(inv_real.valores("temple"))}
    for caso in casos.values():
        for condicion in condiciones(caso["espera"]):
            for campo, esperado in condicion.items():
                assert campo in columnas, f"{caso['id']}: {campo} no es una columna del inventario"
                if isinstance(esperado, dict):
                    assert set(esperado) <= {"min", "max"}, f"{caso['id']}: rango mal escrito en {campo}"
                elif campo in valores:
                    lista = esperado if isinstance(esperado, list) else [esperado]
                    assert {str(v) for v in lista} <= valores[campo], f"{caso['id']}: {campo} = {esperado}"
        for nombre in caso["espera"].get("herramientas", []):
            assert nombre in {h["nombre"] for h in herramientas.REGISTRO}, f"{caso['id']}: {nombre}"


def test_lo_esperado_se_puede_cumplir_con_el_inventario(casos, bultos_reales):
    """Para cada caso existe una respuesta correcta: bultos reales que cumplen lo que se pide."""
    for caso in casos.values():
        espera = caso["espera"]
        validos = candidatos(espera, bultos_reales) if "todos" in espera else bultos_reales
        for condicion in espera.get("alguno", []) + ([espera["primero"]] if "primero" in espera else []):
            assert any(evaluar.cumple(b, condicion) for b in validos), \
                f"{caso['id']}: ningún bulto real cumple {condicion}"
        if "stock_total_min_kg" in espera:
            assert sum(b["stock_kg"] for b in validos) >= espera["stock_total_min_kg"], caso["id"]
        if espera.get("num_productos", {}).get("min") and "todos" in espera:
            assert len(validos) >= espera["num_productos"]["min"], caso["id"]


def test_cantidad_ningun_bulto_cubre_el_pedido_por_si_solo(casos, bultos_reales):
    for caso in casos.values():
        if caso["categoria"] == "cantidad":
            pedido = caso["espera"]["stock_total_min_kg"]
            assert all(b["stock_kg"] < pedido for b in candidatos(caso["espera"], bultos_reales)), caso["id"]


# Lo que pide cada caso de transformacion, al pie de la letra.
PEDIDOS_TRANSFORMACION = {
    "tra-01": dict(grado="430", formato="bobina", acabado="2B", espesor_mm=0.5),
    "tra-02": dict(grado="316L", formato="chapa", acabado="2B", espesor_mm=1, ancho_mm=1000, largo_mm=2000),
    "tra-03": dict(grado="441", formato="fleje", espesor_mm=0.4, ancho_mm=100),
    "tra-04": dict(grado="316L", formato="chapa", acabado="BA", espesor_mm=2, ancho_mm=1000, largo_mm=2000),
}


def test_las_transformaciones_esperadas_son_posibles_y_no_hay_exacto(inv_real, casos):
    for caso_id, pedido in PEDIDOS_TRANSFORMACION.items():
        r, error = herramientas.ejecutar(inv_real, "proponer_transformaciones", pedido)
        assert not error, caso_id
        rutas = set(r["propuestas_por_ruta"])
        assert "exacto" not in rutas, f"{caso_id}: hay un bulto exacto, no es un caso de transformación"
        esperadas = set(casos[caso_id]["espera"].get("rutas", []))
        assert esperadas <= rutas, f"{caso_id}: el motor no propone {esperadas - rutas}"
    # tra-04 (BA) no tiene ninguna transformación posible: lo correcto es decirlo.
    assert herramientas.ejecutar(inv_real, "proponer_transformaciones", PEDIDOS_TRANSFORMACION["tra-04"])[0][
        "propuestas"] == []


def test_lo_imposible_no_existe_de_verdad(inv_real):
    assert dominio.normalizar_formato("tubo") is None
    assert not inv_real.catalogo().resolver("999") and not inv_real.catalogo().resolver("aluminio")
    assert "espejo" not in {a.lower() for a in inv_real.valores("acabado")}


# --- Ejecucion y metricas ---------------------------------------------------------

def test_ejecutar_caso_mide_los_ids_inventados_aunque_se_corrijan(inv, casos):
    modelo = ModeloGuionizado(
        pide("buscar_stock", **BUSCAR_304L, ancho_min=1500, largo_min=3000),
        dice(f"Te recomiendo {INVENTADO}."),
        dice(f"Te recomiendo {CHAPA_304L_A}."))
    r = evaluar.ejecutar_caso(Asistente(modelo, inv), inv, casos["dir-01"])
    assert r["aprobado"] and r["verificada"] and r["citados"] == [CHAPA_304L_A]
    assert r["ids_inventados"] == [INVENTADO] and r["inventados_en_respuesta"] == []
    assert r["reintentada"] and r["ids_sin_evidencia"] == []
    assert r["ids_escritos"] == [CHAPA_304L_A, INVENTADO]
    assert [p["herramienta"] for p in r["traza"]] == ["buscar_stock"]
    json.dumps(r)  # el resultado se puede guardar tal cual


def resultado(**cambios) -> dict:
    base = dict(id="x", categoria="directa", aprobado=True, motivos=[], error=None, verificada=True,
                ids_escritos=["A", "B"], ids_inventados=[], ids_sin_evidencia=[], inventados_en_respuesta=[],
                reintentada=False, llamadas_llm=3, tokens_entrada=10_000, tokens_salida=1_000, ms=1000, pregunta="p")
    return base | cambios


def test_resumir_calcula_las_metricas():
    resultados = [resultado(ms=m) for m in range(1000, 9000, 1000)]                     # 8 aprobados
    resultados.append(resultado(categoria="correo", aprobado=False, motivos=["todos: mal"], verificada=False,
                                ids_inventados=["B"], ms=9000))
    resultados.append(resultado(categoria="correo", ms=10000, reintentada=True))
    resultados.append(evaluar.caso_con_error(resultado(id="roto"), "Límite de peticiones alcanzado."))
    s = evaluar.resumir(resultados)

    assert (s["casos"], s["aprobados"], s["aciertos"], s["errores_proveedor"]) == (10, 9, 0.9, 1)
    assert s["por_categoria"]["correo"] == {"casos": 2, "aprobados": 1, "aciertos": 0.5}
    assert (s["ids_inventados"], s["ids_escritos"], s["tasa_ids_inventados"]) == (1, 20, 0.05)
    assert (s["sustituidas"], s["tasa_sustituidas"], s["corregidas_al_reintentar"]) == (1, 0.1, 1)
    assert (s["latencia_media_ms"], s["latencia_p90_ms"]) == (5500, 9000)
    # 10.000 tokens de entrada a 4 $/M y 1.000 de salida a 20 $/M = 0,04 + 0,02
    assert s["coste_medio_usd"] == 0.06 and s["coste_total_usd"] == 0.6

    texto = evaluar.informe(s, resultados)
    assert "Aciertos: 9/10 (90%)" in texto
    assert "x [correo] p\n    - todos: mal" in texto
    assert "roto: Límite de peticiones alcanzado." in texto


def test_guardar_escribe_un_json_con_fecha(tmp_path):
    resultados = [resultado()]
    ruta = evaluar.guardar(evaluar.resumir(resultados), resultados, tmp_path)
    detalle = json.loads(ruta.read_text(encoding="utf-8"))
    assert ruta.suffix == ".json" and detalle["fecha"][:10] == ruta.name[:10]
    assert detalle["resumen"]["casos"] == 1 and detalle["casos"][0]["id"] == "x"


def test_filtros_por_categoria_id_y_limite(casos):
    todos = list(casos.values())
    assert {c["categoria"] for c in evaluar.filtrar(todos, categorias=["correo"])} == {"correo"}
    assert [c["id"] for c in evaluar.filtrar(todos, ids=["dir-01", "tra-02"])] == ["dir-01", "tra-02"]
    assert len(evaluar.filtrar(todos, limite=5)) == 5


def test_sin_clave_de_api_termina_con_un_mensaje_claro(monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_FOUNDRY_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(evaluar.config, "PROVEEDOR", "foundry")
    monkeypatch.setattr(evaluar, "guardar", lambda *a, **k: pytest.fail("no debe guardar nada"))
    assert evaluar.main(["--limite", "1"]) == 2
    assert "Falta la clave de API" in capsys.readouterr().err


def test_listar_no_necesita_clave(monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_FOUNDRY_API_KEY", raising=False)
    assert evaluar.main(["--listar", "--categoria", "ambigua"]) == 0
    salida = capsys.readouterr().out
    assert "amb-01" in salida and "3 casos" in salida
