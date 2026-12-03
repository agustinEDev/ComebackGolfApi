"""
La vuelta de Apple con la app de verdad (sus middlewares), sin base de datos (ADR-060):
exenta de CSRF (Apple no manda nuestra cabecera), con no-referrer pese a la política
general de cabeceras, y vincular sin CSRF sigue rechazado por el middleware.
"""

from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from main import app
from src.config.dependencies import get_apple_sign_in_service, get_cifrado_de_secretos
from src.config.rate_limit import limiter
from src.config.settings import settings
from tests.unit.modules.user.apple_de_prueba import NONCE, AppleFalso, cifrado, sello

STATE = "login:" + "f" * 32


@pytest.fixture
def cliente(monkeypatch):
    # El CSRF de verdad: en los tests va apagado salvo con TEST_CSRF
    monkeypatch.setenv("TEST_CSRF", "true")
    monkeypatch.setattr(type(settings), "apple_habilitado", property(lambda s: True))
    app.dependency_overrides[get_cifrado_de_secretos] = cifrado
    app.dependency_overrides[get_apple_sign_in_service] = AppleFalso
    limiter.reset()
    yield TestClient(app, follow_redirects=False)
    app.dependency_overrides.pop(get_cifrado_de_secretos, None)
    app.dependency_overrides.pop(get_apple_sign_in_service, None)
    limiter.reset()


def test_callback_through_the_app_needs_no_csrf_and_keeps_no_referrer(cliente):
    """
    Given: La app entera, sin cabecera ni cookie CSRF (como llega Apple)
    When: POST /api/v1/auth/apple/callback
    Then: 303 con el ticket; Referrer-Policy no-referrer y Cache-Control no-store, aunque
          la política general de cabeceras ponga otros
    """
    r = cliente.post("/api/v1/auth/apple/callback", data={"code": "c1", "state": STATE})

    assert r.status_code == 303, r.text
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["cache-control"] == "no-store"
    consulta = parse_qs(urlsplit(r.headers["location"]).query)
    assert sello().abre(consulta["ticket"][0]).code == "c1"


def test_link_through_the_app_without_csrf_is_refused(cliente):
    """
    Given: La app entera, sin cabecera CSRF
    When: POST /api/v1/auth/apple/link (y /native/link)
    Then: 403 del middleware: vincular no está exento
    """
    for ruta in ("/api/v1/auth/apple/link", "/api/v1/auth/apple/native/link"):
        r = cliente.post(ruta, json={"ticket": "t", "nonce": NONCE})
        assert r.status_code == 403, ruta


def test_login_through_the_app_needs_no_csrf(cliente):
    """
    Given: La app entera con el CSRF de verdad, sin cabecera
    When: POST /api/v1/auth/apple con un ticket que no vale
    Then: Llega a la ruta (400 APPLE_AUTH_FAILED), no el 403 del CSRF: entrar es público
    """
    r = cliente.post("/api/v1/auth/apple", json={"ticket": "no-vale", "nonce": NONCE})

    assert (r.status_code, r.json()["error_code"]) == (400, "APPLE_AUTH_FAILED")
