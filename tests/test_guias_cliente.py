"""Visitante y cliente: leen la guia de casos de uso, preguntan solo lo imprescindible y asi se evaluan.

No llaman a ningun LLM.

Uso:  python -m pytest
"""

import re

import pytest

from asistente import dominio, roles
from asistente.agente import Asistente
from eval import evaluar
from test_asistente import ModeloGuionizado, dice

GUIA = roles.RUTA_CASOS_USO.read_text(encoding="utf-8").strip()
COMO_CLIENTE = dominio.PUBLICOS[0]["como"]


@pytest.mark.parametrize("rol", [roles.VISITANTE, roles.CLIENTE], ids=["visitante", "cliente"])
def test_visitante_y_cliente_leen_la_guia_y_la_regla_de_cliente(rol):
    assert GUIA in rol.sistema and COMO_CLIENTE in rol.sistema


@pytest.mark.parametrize("rol", [roles.VISITANTE, roles.CLIENTE], ids=["visitante", "cliente"])
def test_visitante_y_cliente_no_reciben_instrucciones_de_comercial(rol):
    assert "CC-01" not in rol.sistema
    assert dominio.PUBLICOS[1]["como"] not in rol.sistema


def test_el_comercial_sigue_con_las_dos_guias():
    sistema = roles.COMERCIAL.sistema
    assert GUIA in sistema and "CC-01" in sistema and COMO_CLIENTE in sistema


def test_solo_se_pregunta_antes_si_falta_lo_imprescindible():
    # Compatible con "si trae grado, formato y espesor, cita ya el bulto": la cantidad no frena la respuesta.
    assert "grado (o el uso y qué debe aguantar), formato y espesor o medidas" in COMO_CLIENTE
    assert "aunque falte la cantidad" in COMO_CLIENTE
    assert "uso, condiciones, formato, medidas y cantidad, y mientras" not in COMO_CLIENTE


def test_la_guia_no_exige_la_cantidad():
    assert "| No: se pregunta junto a la recomendación |" in GUIA
    # La guia la lee tambien el comercial, que no tiene boton: el boton va solo en el prompt del cliente.
    assert "Pedir precio a un comercial" not in GUIA


# --- La evaluacion prueba lo que ve cada uno --------------------------------------

class ModeloQueApunta(ModeloGuionizado):
    def completar(self, sistema, mensajes, herramientas):
        self.sistemas = getattr(self, "sistemas", []) + [sistema]
        return super().completar(sistema, mensajes, herramientas)


@pytest.mark.parametrize("categoria, rol", [("cliente", roles.CLIENTE), ("comercial", roles.COMERCIAL),
                                            ("directa", roles.COMERCIAL)])
def test_cada_caso_se_evalua_con_el_perfil_que_le_toca(inv, categoria, rol):
    modelo = ModeloQueApunta(dice("¿Qué grosor necesita?"))
    caso = {"id": "x", "categoria": categoria, "pregunta": "Necesito chapa", "previos": [],
            "espera": {"termina_en_pregunta": True}}
    assert evaluar.ejecutar_caso(Asistente(modelo, inv), inv, caso)["aprobado"]
    assert modelo.sistemas == [rol.sistema]


def test_en_el_primer_turno_del_cliente_falta_algo_imprescindible():
    # Si el primer mensaje ya diera el espesor, lo correcto seria recomendar y no preguntar.
    espesor = re.compile(r"\d\s*mm|milímetro|pulgada", re.IGNORECASE)
    casos = [c for c in evaluar.cargar_casos(evaluar.RUTA_PUBLICOS) if c["categoria"] == "cliente" and c["previos"]]
    assert casos
    assert [c["id"] for c in casos if espesor.search(c["previos"][0]["pregunta"])] == []
