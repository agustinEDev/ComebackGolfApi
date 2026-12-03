"""
El lector de los avisos de Apple (ADR-062): uno por proceso, con el bundle id y el Services
ID como audiencias; con Apple apagado no se construye.
"""

import pytest

from src.config import settings as modulo_settings
from src.config.dependencies import identidad_externa


@pytest.fixture(autouse=True)
def sin_lector(monkeypatch):
    monkeypatch.setattr(identidad_externa, "_lector_de_avisos", {})


def test_with_apple_off_the_reader_is_not_built(monkeypatch):
    """Given Apple apagado / When se pide el lector / Then RuntimeError."""
    monkeypatch.setattr(
        type(modulo_settings.settings), "apple_habilitado", property(lambda s: False)
    )

    with pytest.raises(RuntimeError):
        identidad_externa.get_lector_de_avisos_de_apple()


def test_with_apple_on_the_reader_is_one_per_process_with_both_client_ids(monkeypatch):
    """Given Apple encendido / When se pide dos veces / Then el mismo, con las dos audiencias."""
    ajustes = modulo_settings.settings
    monkeypatch.setattr(type(ajustes), "apple_habilitado", property(lambda s: True))
    monkeypatch.setattr(ajustes, "APPLE_BUNDLE_ID", " com.comebackgolf.app ")
    monkeypatch.setattr(ajustes, "APPLE_SERVICES_ID", "com.comebackgolf.signin")

    primero = identidad_externa.get_lector_de_avisos_de_apple()

    assert identidad_externa.get_lector_de_avisos_de_apple() is primero
    assert primero._audiencias == ["com.comebackgolf.app", "com.comebackgolf.signin"]
