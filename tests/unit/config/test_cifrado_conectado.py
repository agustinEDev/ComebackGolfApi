"""
El cifrado de los secretos de Apple llega al que resuelve la cuenta (ADR-060): con Apple
apagado no hay (y Google sigue igual); con Apple encendido, el de APPLE_TOKEN_KEY.
"""

import base64

from src.config import dependencies
from src.config.dependencies import comun
from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
)


def test_get_cifrado_with_apple_disabled_returns_none(monkeypatch):
    """
    Given: Apple apagado
    When: Se pide el cifrado
    Then: None
    """
    monkeypatch.setattr(type(comun.settings), "apple_habilitado", property(lambda s: False))

    assert dependencies.get_cifrado_de_secretos() is None


def test_get_cifrado_with_apple_enabled_uses_the_token_key(monkeypatch):
    """
    Given: Apple encendido con una APPLE_TOKEN_KEY
    When: Se pide el cifrado
    Then: Cifra y descifra con esa clave
    """
    monkeypatch.setattr(type(comun.settings), "apple_habilitado", property(lambda s: True))
    monkeypatch.setattr(
        comun.settings, "APPLE_TOKEN_KEY", base64.b64encode(bytes(range(32))).decode()
    )

    cifrado = dependencies.get_cifrado_de_secretos()

    sellado = cifrado.cifra("r.t", contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
    assert cifrado.descifra(sellado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE) == "r.t"


def test_google_login_use_case_gets_the_cipher_into_its_resolver():
    """
    Given: El proveedor del caso de uso de Google
    When: Se construye con un cifrado
    Then: Su resolutor lo tiene (el mismo servicio común que usará Apple)
    """
    from unittest.mock import MagicMock

    cifrado = MagicMock()
    caso = dependencies.get_google_login_use_case(
        uow=MagicMock(),
        token_service=MagicMock(),
        google_oauth_service=MagicMock(),
        register_device_use_case=MagicMock(),
        aviso=MagicMock(),
        security_audit=MagicMock(),
        email_service=MagicMock(),
        cifrado=cifrado,
    )

    assert caso._resuelve._cifrado is cifrado
