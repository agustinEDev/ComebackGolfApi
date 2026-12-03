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


def test_the_reader_and_the_sign_in_share_one_jwks_client(monkeypatch):
    """
    Given: Apple encendido
    When: Se piden el lector de avisos y el servicio de Apple
    Then: Usan el MISMO cliente del JWKS: una caché y una sola espera entre recargas (M3)
    """
    from src.config.dependencies import comun

    ajustes = modulo_settings.settings
    monkeypatch.setattr(type(ajustes), "apple_habilitado", property(lambda s: True))
    monkeypatch.setattr(ajustes, "APPLE_BUNDLE_ID", "com.comebackgolf.app")
    monkeypatch.setattr(ajustes, "APPLE_SERVICES_ID", "com.comebackgolf.signin")
    monkeypatch.setattr(comun, "_claves_de_apple", {})
    monkeypatch.setattr(comun, "_servicio_de_apple", {})
    monkeypatch.setattr(comun.ConfiguracionDeApple, "desde_settings", lambda _s: "config")
    monkeypatch.setattr(comun, "AppleSignInService", lambda config, claves: claves)

    lector = identidad_externa.get_lector_de_avisos_de_apple()

    assert lector._claves is comun.get_apple_sign_in_service()
    assert lector._claves is comun.get_claves_de_apple()
    assert lector._claves.cooldown_duration == 300


def test_the_notifications_limit_allows_apple_bursts():
    """Given el límite de los avisos / Then 300 por minuto y red: Apple manda ráfagas."""
    from src.config.rate_limit import APPLE_NOTIFICATIONS_LIMIT

    assert APPLE_NOTIFICATIONS_LIMIT == "300/minute"
