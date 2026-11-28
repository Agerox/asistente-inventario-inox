"""Adaptadores de modelo: que cada uno se conecta como toca, sin red ni clave."""

from types import SimpleNamespace

import pytest

from asistente import config
from asistente.proveedor import (
    ErrorProveedor,
    ProveedorAnthropic,
    ProveedorFoundry,
    crear_proveedor,
    msg_usuario,
)


class ClienteFalso:
    """Imita client.beta.messages.create y guarda los argumentos recibidos."""

    def __init__(self) -> None:
        self.recibido: dict = {}
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._crear))

    def _crear(self, **kwargs):
        self.recibido = kwargs
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text="hola")],
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=1, output_tokens=1,
                                  cache_read_input_tokens=0, cache_creation_input_tokens=0),
        )


def _llamar(proveedor: ProveedorAnthropic, monkeypatch) -> dict:
    cliente = ClienteFalso()
    monkeypatch.setattr(proveedor, "_crear_cliente", lambda: cliente)
    respuesta = proveedor.completar("sistema", [msg_usuario("hola")], [])
    assert respuesta.texto == "hola"
    return cliente.recibido


def test_foundry_se_elige_por_nombre():
    assert isinstance(crear_proveedor("foundry"), ProveedorFoundry)


def test_foundry_no_pide_el_reintento_del_servidor(monkeypatch):
    # Foundry rechaza la beta de fallbacks; la API de Anthropic si la usa.
    enviado = _llamar(ProveedorFoundry(modelo="despliegue"), monkeypatch)
    assert enviado["model"] == "despliegue"
    assert "betas" not in enviado and "fallbacks" not in enviado

    monkeypatch.setattr(config, "ANTHROPIC_URL", None)   # API directa de Anthropic
    enviado = _llamar(ProveedorAnthropic(modelo="claude-opus-5-5"), monkeypatch)
    assert enviado["fallbacks"] == "default"


def test_claude_en_azure_por_url_no_pide_el_reintento_y_usa_esa_url(monkeypatch):
    # Con ANTHROPIC_BASE_URL (Claude en Azure con las claves del hackathon) el endpoint
    # rechaza la peticion entera si lleva la beta de fallbacks.
    monkeypatch.setattr(config, "ANTHROPIC_URL", "https://recurso.services.ai.azure.com/anthropic")
    monkeypatch.setattr(config, "ANTHROPIC_CLAVE", "clave-falsa")
    enviado = _llamar(ProveedorAnthropic(modelo="claude-opus-5-5"), monkeypatch)
    assert "betas" not in enviado and "fallbacks" not in enviado
    cliente = ProveedorAnthropic()._crear_cliente()
    assert str(cliente.base_url).startswith("https://recurso.services.ai.azure.com/anthropic")


def test_foundry_sin_credenciales_da_un_error_claro(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_FOUNDRY_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_FOUNDRY_RESOURCE", raising=False)
    proveedor = ProveedorFoundry()  # crear el proveedor no falla: el cliente es perezoso
    with pytest.raises(ErrorProveedor, match="ANTHROPIC_FOUNDRY_API_KEY"):
        proveedor.completar("sistema", [msg_usuario("hola")], [])
