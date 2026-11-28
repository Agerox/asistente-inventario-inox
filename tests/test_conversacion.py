"""Como conversa el asistente: personalidad, cliente o comercial, guias de casos de uso y casos de evaluacion.

No llaman a ningun LLM. Comprueban que las reglas llegan al modelo y que los casos
estan bien formados; que el modelo las cumpla solo se ve con la evaluacion real.

Uso:  python -m pytest
"""

import re
from pathlib import Path

import pytest

from asistente import __main__ as terminal
from asistente import dominio, herramientas, roles
from asistente.agente import Asistente
from asistente.datos import ErrorDatos
from eval import evaluar
from test_asistente import CHAPA_316L_2B, ModeloGuionizado, dice, pide

SISTEMA = roles.COMERCIAL.sistema


# --- Personalidad ----------------------------------------------------------------

def test_trata_de_usted_y_responde_breve_sin_plantilla():
    assert "Trata siempre de usted" in SISTEMA
    assert "Respuestas cortas pero con sentido" in SISTEMA and "No sigas una plantilla" in SISTEMA
    assert "Sé breve: quien lee es un comercial con prisa" not in SISTEMA


def test_pregunta_dos_o_tres_cosas_hasta_entender_la_necesidad():
    assert "En cada mensaje, como mucho dos o tres" in SISTEMA
    assert "haz una sola pregunta concreta" not in SISTEMA


def test_se_pueden_citar_todos_los_bultos_de_una_combinacion():
    assert "si la herramienta devuelve una combinacion, cita todos sus bultos" in SISTEMA


def test_nada_de_lo_que_lee_el_modelo_le_manda_usar_una_herramienta_desactivada(inv):
    activas = {h["nombre"] for h in herramientas.esquemas(roles.COMERCIAL)}
    desactivadas = {"alternativas"} - activas
    # Textos que llegan al modelo: prompt (con las guias) y avisos de las herramientas.
    sin_stock, _ = herramientas.ejecutar(inv, "buscar_stock", {"grado": "316L", "espesor_min": 77, "espesor_max": 77})
    sin_regla, _ = herramientas.ejecutar(inv, "proponer_transformaciones",
                                         {"grado": "316L", "formato": "chapa", "espesor_mm": 77})
    avisos = [str(sin_stock.get("aviso", "")), str(sin_regla.get("aviso", ""))]
    assert all(avisos)
    for nombre in desactivadas:
        for texto in [SISTEMA, roles.CLIENTE.sistema, *avisos]:
            assert f"({nombre})" not in texto and f"con {nombre}" not in texto and f"`{nombre}`" not in texto


@pytest.mark.parametrize("texto", ["hola", "gracias"])
def test_los_textos_fijos_tratan_de_usted(inv, texto):
    respuesta = Asistente(ModeloGuionizado(), inv).responder(texto).texto
    for tuteo in ("Puedes", "puedes", "necesitas", "pregúntame", " te ", "Pega "):
        assert tuteo not in respuesta, tuteo


# --- Cliente o comercial ---------------------------------------------------------

def test_distingue_cliente_y_comercial_sin_preguntarlo():
    assert [p["publico"] for p in dominio.PUBLICOS] == ["Cliente", "Comercial"]
    assert all(p["senales"] in SISTEMA and p["como"] in SISTEMA for p in dominio.PUBLICOS)
    assert "Si no está claro quién escribe, trátalo como cliente" in SISTEMA
    assert all(n["nivel"] in SISTEMA and n["como"] in SISTEMA for n in dominio.NIVELES)


def test_al_cliente_se_le_pregunta_antes_y_se_le_remite_a_un_comercial():
    como = dominio.PUBLICOS[0]["como"]
    assert "antes de proponerle un bulto concreto" in como and "mientras tanto no cite bultos" in como
    assert "presupuesto" in como and "sin inventar teléfonos" in como
    assert "nunca una que incumpla un requisito de uso" in como


# --- Guias de casos de uso -------------------------------------------------------

@pytest.mark.parametrize("ruta, codigo, ultimo", [
    (roles.RUTA_CASOS_USO, "CU", 7), (roles.RUTA_CASOS_COMERCIAL, "CC", 7)])
def test_las_guias_llegan_al_modelo_sin_datos_que_copiar(ruta, codigo, ultimo):
    guia = ruta.read_text(encoding="utf-8").strip()
    assert guia in SISTEMA
    assert all(f"{codigo}-0{n}" in guia for n in range(1, ultimo + 1))
    assert not re.search(r"\bB-\d", guia)
    del_asistente = [l for l in guia.splitlines() if l.startswith("> **Asistente:**")]
    assert del_asistente and not [l for l in del_asistente if re.search(r"\d", l)]


def test_las_guias_no_contradicen_las_reglas_del_reto():
    guias = "".join(r.read_text(encoding="utf-8").lower()
                    for r in (roles.RUTA_CASOS_USO, roles.RUTA_CASOS_COMERCIAL))
    for fuera in ("otro almacén", "grado igual o superior", "explicar_termino", "rotación", "prioridad", "margen"):
        assert fuera not in guias, fuera


# --- Evaluacion: menciones y varios turnos ---------------------------------------

DOS_TURNOS = """
por_defecto: {verificada: true}
casos:
  - id: dos-01
    categoria: cliente
    previos:
      - pregunta: Necesito chapa para un deposito.
        espera: {num_productos: {max: 0}, termina_en_pregunta: true, no_menciona: [tienes]}
    pregunta: 316L 2B de 2 mm.
    espera: {num_productos: {min: 1}, herramientas: [buscar_stock], menciona_cada: [[comercial], [presupuesto]]}
"""
BUSCAR = dict(grado="316L", formato="chapa", acabado="2B", espesor_min=2, espesor_max=2)


def dos_turnos(tmp_path, texto=DOS_TURNOS):
    ruta = tmp_path / "dos.yaml"
    ruta.write_text(texto, encoding="utf-8")
    return evaluar.cargar_casos(ruta)[0]


def test_los_turnos_previos_se_cargan_y_se_validan(tmp_path):
    assert dos_turnos(tmp_path)["previos"][0]["espera"]["verificada"] is True
    with pytest.raises(ValueError, match="grado_correcto"):
        dos_turnos(tmp_path, DOS_TURNOS.replace("termina_en_pregunta", "grado_correcto"))


def test_dos_turnos_en_la_misma_conversacion(inv, tmp_path):
    modelo = ModeloGuionizado(
        dice("¿Qué grosor y cuánta cantidad necesita?"),
        pide("buscar_stock", **BUSCAR),
        dice(f"Le propongo {CHAPA_316L_2B}. Pida presupuesto a un comercial."))
    r = evaluar.ejecutar_caso(Asistente(modelo, inv), inv, dos_turnos(tmp_path))
    assert r["aprobado"], r["motivos"]
    assert r["llamadas_llm"] == 3 and len(r["turnos"]) == 2
    assert any("deposito" in m.get("texto", "") for m in modelo.mensajes_recibidos[-1])


def test_recomendar_sin_preguntar_y_tutear_suspende_el_primer_turno(inv, tmp_path):
    modelo = ModeloGuionizado(
        pide("buscar_stock", **BUSCAR), dice(f"Aquí tienes {CHAPA_316L_2B}."),
        dice(f"{CHAPA_316L_2B}: pida presupuesto a un comercial."))
    r = evaluar.ejecutar_caso(Asistente(modelo, inv), inv, dos_turnos(tmp_path))
    assert [m.split(":")[:2] for m in r["motivos"]] == [
        ["turno 1", " num_productos"], ["turno 1", " termina_en_pregunta"], ["turno 1", " no_menciona"]]


def test_se_puede_evaluar_otro_fichero_de_casos(capsys):
    assert evaluar.main(["--casos", str(evaluar.RUTA_NIVELES), "--listar"]) == 0
    assert "12 casos" in capsys.readouterr().out


# --- Los ficheros de casos -------------------------------------------------------

@pytest.fixture(scope="module")
def publicos():
    return {c["id"]: c for c in evaluar.cargar_casos(evaluar.RUTA_PUBLICOS)}


@pytest.fixture(scope="module")
def niveles():
    return {c["id"]: c for c in evaluar.cargar_casos(evaluar.RUTA_NIVELES)}


def test_hay_treinta_casos_de_cliente_y_treinta_de_comercial(publicos):
    assert set(publicos) == {f"{v}-{n:02d}" for v in ("cli", "com") for n in range(1, 31)}


def test_el_cliente_recibe_una_pregunta_antes_de_la_recomendacion(publicos):
    for n in range(1, 31):
        caso = publicos[f"cli-{n:02d}"]
        if n in (25, 26, 27):
            assert caso["previos"] == [], caso["id"]
            continue
        espera = caso["previos"][0]["espera"]
        assert espera["num_productos"] == {"max": 0} and espera["termina_en_pregunta"] is True, caso["id"]


def test_a_nadie_se_le_tutea(publicos, niveles):
    for caso in [*publicos.values(), *niveles.values()]:
        if "borrador" in caso["espera"].get("menciona", []):
            continue
        for turno in [*caso["previos"], caso]:
            assert {"tienes", "puedes"} <= set(turno["espera"]["no_menciona"]), caso["id"]


def test_solo_el_comercial_menos_tecnico_recibe_antes_una_pregunta(niveles):
    assert len(niveles) == 12
    for caso in niveles.values():
        assert len(caso["previos"]) == (1 if caso["categoria"] == "basico" else 0), caso["id"]


def test_los_casos_no_dependen_de_datos_que_no_existen(publicos, niveles):
    for caso in [*publicos.values(), *niveles.values()]:
        texto = " ".join(t["pregunta"] for t in [*caso["previos"], caso])
        assert not re.search(r"\b(Madrid|Barcelona|Valencia|almacén)\b", texto), caso["id"]
        for turno in [*caso["previos"], caso]:
            # Que bulto debe salir solo se puede afirmar mirando el inventario real: pendiente.
            assert not {"todos", "alguno", "primero"} & set(turno["espera"]), caso["id"]


# --- Los textos de las pantallas --------------------------------------------------

RAIZ = Path(__file__).resolve().parent.parent
PANTALLAS = ["servidor/static/app.js", "servidor/static/index.html", "servidor/api.py", "servidor/avisos.py",
             "app.py", "asistente/proveedor.py", "asistente/agente.py",
             "asistente/datos_reto.py", "asistente/vectorizar.py", "eval/evaluar.py"]
TUTEOS = ["¿Qué acero necesitas", "Pregunta por un material", "Pregunta por voz", "pega un correo",
          "te recomiendo", "Tus conversaciones", "Tu consulta", "Espera a que", "Espera unos", "Vuelve a intentarlo", "Vuelve a preguntar",
          "Prueba con", "o pulsa", "Añade una pregunta", "Abre la app", "Te ha respondido", "Tienes la",
          "Tienes los", "Reformula la", "Escribe una", "Escribe la consulta", "pega el correo", "Revisa la",
          "Revisa ", "te muestro"]


def sin_comentarios(texto: str) -> str:
    return "\n".join(l for l in texto.splitlines() if not l.lstrip().startswith(("#", "//", "<!--")))


@pytest.mark.parametrize("ruta", PANTALLAS)
def test_las_pantallas_tratan_de_usted(ruta):
    texto = sin_comentarios((RAIZ / ruta).read_text(encoding="utf-8"))
    assert [t for t in TUTEOS if t in texto] == []


# --- Los casos comprueban que se busca en el inventario ---------------------------

def test_los_casos_con_recomendacion_exigen_buscar_en_el_inventario(publicos, niveles):
    for caso in [*publicos.values(), *niveles.values()]:
        espera = caso["espera"]
        if espera.get("num_productos", {}).get("max") == 0 or espera.get("termina_en_pregunta"):
            continue
        assert espera.get("herramientas") == ["buscar_stock"], caso["id"]


# --- Sin el Excel del inventario --------------------------------------------------

def _sin_excel():
    raise ErrorDatos("No se encuentra el Excel del inventario")


def test_la_terminal_lo_explica_sin_traza(monkeypatch, capsys):
    monkeypatch.setattr(terminal, "crear_proveedor", lambda: None)
    monkeypatch.setattr(terminal, "crear_inventario", _sin_excel)
    assert terminal.main() == 1
    assert "No se encuentra el Excel" in capsys.readouterr().err


def test_la_evaluacion_lo_explica_sin_traza(monkeypatch, capsys):
    monkeypatch.setattr(evaluar, "falta_clave", lambda: False)
    monkeypatch.setattr(evaluar, "crear_inventario", _sin_excel)
    assert evaluar.main(["--limite", "1"]) == 2
    assert "No se encuentra el Excel" in capsys.readouterr().err
