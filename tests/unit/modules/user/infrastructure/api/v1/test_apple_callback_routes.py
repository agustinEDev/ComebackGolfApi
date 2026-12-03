"""
La vuelta de Apple (ADR-060): siempre 303 al front, sin caché ni Referer; el `state`, con
su forma exacta (y «.app» solo por la vuelta de la app); el código sellado en el ticket,
con el nombre la primera vez; los errores de Apple, a una lista corta. Con Apple apagado,
404. Nada de lo que trae Apple va al log.
"""

import json
import logging
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.config import settings as modulo_settings
from src.config.dependencies import get_sello_de_vuelta
from src.config.rate_limit import limiter
from src.modules.user.infrastructure.api.v1.apple_callback_routes import router
from tests.unit.modules.user.apple_de_prueba import sello

FRONT = "https://www.comebackgolf.com"
STATE = "login:" + "a" * 32
STATE_DE_LA_APP = "link:" + "0123456789abcdef" * 2 + ".app"


@pytest.fixture(autouse=True)
def apple_encendido(monkeypatch):
    monkeypatch.setattr(
        type(modulo_settings.settings), "apple_habilitado", property(lambda s: True)
    )
    monkeypatch.setattr(modulo_settings.settings, "FRONTEND_URL", FRONT)
    limiter.reset()


def _cliente() -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/auth")
    app.dependency_overrides[get_sello_de_vuelta] = sello
    return TestClient(app, follow_redirects=False)


def _vuelve(datos: dict, ruta: str = "/api/v1/auth/apple/callback"):
    return _cliente().post(ruta, data=datos)


def _destino(respuesta) -> tuple[str, dict[str, list[str]]]:
    partes = urlsplit(respuesta.headers["location"])
    return f"{partes.scheme}://{partes.netloc}{partes.path}", parse_qs(partes.query)


def test_callback_with_code_redirects_303_to_front_with_ticket_and_state():
    """
    Given: Apple vuelve con code, id_token, state válido y el nombre (primera vez)
    When: POST /apple/callback
    Then: 303 a <front>/auth/apple/callback con ticket y state; no-store y no-referrer;
          el ticket lleva el código, sin from_app, y el nombre (no el correo del JSON)
    """
    usuario = {"name": {"firstName": "Ana", "lastName": "Lopez"}, "email": "x@privaterelay"}
    respuesta = _vuelve(
        {"code": "c.0.abc", "id_token": "x.y.z", "state": STATE, "user": json.dumps(usuario)}
    )

    assert respuesta.status_code == 303
    assert respuesta.headers["cache-control"] == "no-store"
    assert respuesta.headers["referrer-policy"] == "no-referrer"
    destino, consulta = _destino(respuesta)
    assert destino == f"{FRONT}/auth/apple/callback"
    assert consulta["state"] == [STATE]
    vuelta = sello().abre(consulta["ticket"][0])
    assert (vuelta.code, vuelta.from_app) == ("c.0.abc", False)
    assert (vuelta.first_name, vuelta.last_name) == ("Ana", "Lopez")


def test_app_callback_redirects_to_app_page_and_seals_from_app():
    """
    Given: La vuelta de la app de Android, con state «.app»
    When: POST /apple/app-callback
    Then: 303 a <front>/auth/apple/app-callback; el ticket dice from_app
    """
    respuesta = _vuelve({"code": "c1", "state": STATE_DE_LA_APP}, "/api/v1/auth/apple/app-callback")

    destino, consulta = _destino(respuesta)
    assert destino == f"{FRONT}/auth/apple/app-callback"
    assert sello().abre(consulta["ticket"][0]).from_app is True


@pytest.mark.parametrize(
    ("state", "ruta"),
    [
        (None, "/api/v1/auth/apple/callback"),
        ("", "/api/v1/auth/apple/callback"),
        ("login:" + "a" * 31, "/api/v1/auth/apple/callback"),
        ("login:" + "a" * 33, "/api/v1/auth/apple/callback"),
        ("login:" + "A" * 32, "/api/v1/auth/apple/callback"),
        ("other:" + "a" * 32, "/api/v1/auth/apple/callback"),
        ("login:" + "a" * 32 + "\n", "/api/v1/auth/apple/callback"),
        (" login:" + "a" * 32, "/api/v1/auth/apple/callback"),
        # «.app» solo y siempre por la vuelta de la app
        (STATE_DE_LA_APP, "/api/v1/auth/apple/callback"),
        (STATE, "/api/v1/auth/apple/app-callback"),
    ],
)
def test_callback_with_invalid_state_redirects_generic_error_without_state(state, ruta):
    """
    Given: Un state que no tiene la forma exacta (o «.app» por la vuelta que no toca)
    When: Apple vuelve
    Then: 303 con error=generic y sin state ni ticket
    """
    datos = {"code": "c1"} if state is None else {"code": "c1", "state": state}

    _, consulta = _destino(_vuelve(datos, ruta))

    assert consulta == {"error": ["generic"]}


@pytest.mark.parametrize(
    ("error_de_apple", "esperado"),
    [
        ("user_cancelled_authorize", "user_cancelled_authorize"),
        ("invalid_request", "generic"),
        ("<script>", "generic"),
    ],
)
def test_callback_with_apple_error_maps_to_allowlist(error_de_apple, esperado):
    """
    Given: Apple vuelve con un error y un state válido
    When: POST /apple/callback
    Then: 303 con el error de la lista corta y el state; sin ticket
    """
    _, consulta = _destino(_vuelve({"error": error_de_apple, "state": STATE}))

    assert consulta == {"error": [esperado], "state": [STATE]}


@pytest.mark.parametrize(
    "datos",
    [
        {"state": STATE},  # sin código
        {"state": STATE, "code": ""},
        {"state": STATE, "code": "c" * 513},  # pasa del tope
        {"state": STATE, "code": "con espacio"},
        {"state": STATE, "code": "c1", "id_token": "t" * 4097},
        {"state": STATE, "code": "c1", "user": "u" * 1025},
    ],
)
def test_callback_with_bad_field_redirects_generic_error(datos):
    """
    Given: Un state válido y otro campo que falta, no tiene la forma o pasa de su tope
    When: Apple vuelve
    Then: 303 con error=generic y el state (ya comprobado), sin ticket
    """
    _, consulta = _destino(_vuelve(datos))

    assert consulta == {"error": ["generic"], "state": [STATE]}


def test_callback_with_code_at_the_cap_is_sealed():
    """
    Given: Un código justo en el tope (512)
    When: Apple vuelve
    Then: Se sella
    """
    _, consulta = _destino(_vuelve({"state": STATE, "code": "c" * 512}))

    assert sello().abre(consulta["ticket"][0]).code == "c" * 512


@pytest.mark.parametrize(
    "usuario",
    [
        "no es json",
        json.dumps(["lista"]),
        json.dumps({"name": "Ana Lopez"}),
        json.dumps({"name": {"firstName": "A" * 101, "lastName": 3}}),
    ],
)
def test_callback_with_unusable_user_json_seals_without_name(usuario):
    """
    Given: Un `user` que no trae un nombre utilizable
    When: Apple vuelve
    Then: Se sella igual, sin nombre: el front pedirá completar el perfil
    """
    _, consulta = _destino(_vuelve({"state": STATE, "code": "c1", "user": usuario}))

    vuelta = sello().abre(consulta["ticket"][0])
    assert (vuelta.first_name, vuelta.last_name) == (None, None)


def test_callback_with_a_file_redirects_generic_error():
    """
    Given: Un formulario multipart con el código como fichero
    When: POST /apple/callback
    Then: 303 con error=generic: un fichero nunca es el código
    """
    respuesta = _cliente().post(
        "/api/v1/auth/apple/callback",
        data={"state": STATE},
        files={"code": ("a.txt", b"c1")},
    )

    # Sin ticket y con error=generic. El state puede volver o no: según cómo lo parta
    # Starlette, el fichero se rechaza al leer el formulario (sin state) o al leer el
    # código (con el state ya comprobado)
    consulta = _destino(respuesta)[1]
    assert consulta["error"] == ["generic"]
    assert "ticket" not in consulta


def test_callback_never_logs_what_apple_sends(caplog):
    """
    Given: Una vuelta con código, id_token, state y nombre
    When: Apple vuelve
    Then: Nada de eso aparece en el log
    """
    caplog.set_level(logging.DEBUG)
    usuario = json.dumps({"name": {"firstName": "Secretina", "lastName": "Lopez"}})

    _vuelve({"code": "codigo-secreto", "id_token": "tok-secreto", "state": STATE, "user": usuario})

    for secreto in ("codigo-secreto", "tok-secreto", STATE, "Secretina"):
        assert secreto not in caplog.text


@pytest.mark.parametrize("ruta", ["/api/v1/auth/apple/callback", "/api/v1/auth/apple/app-callback"])
def test_callback_with_apple_disabled_answers_404(monkeypatch, ruta):
    """
    Given: Apple apagado
    When: Apple (o cualquiera) vuelve
    Then: 404, sin redirigir
    """
    monkeypatch.setattr(
        type(modulo_settings.settings), "apple_habilitado", property(lambda s: False)
    )

    respuesta = _vuelve({"code": "c1", "state": STATE}, ruta)

    assert respuesta.status_code == 404
    assert "location" not in respuesta.headers


def test_callback_with_state_over_cap_redirects_without_state():
    """
    Given: Un state que pasa de su tope
    When: Apple vuelve
    Then: error=generic sin state: el que falló es él
    """
    _, consulta = _destino(_vuelve({"state": "login:" + "a" * 60, "code": "c1"}))

    assert consulta == {"error": ["generic"]}
