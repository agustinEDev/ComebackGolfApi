"""
Las rutas del código por correo (ADR-061) y de los avisos de Apple (ADR-062), con el router
montado solo y los casos de uso falsos.

POST /auth/reauthenticate/code:

| Caso | El caso de uso                         | Respuesta                                       |
|------|----------------------------------------|-------------------------------------------------|
| C1   | lo manda                               | 202 {message, expires_in}                       |
| C2   | AccountHasPasswordError                | 409 ACCOUNT_HAS_PASSWORD                        |
| C3   | ReauthenticationNeedsVerifiedEmail     | 403 REAUTHENTICATION_NEEDS_VERIFIED_EMAIL       |
| C4   | ReauthenticationCodeNotSent            | 502 REAUTHENTICATION_CODE_NOT_SENT              |
| C5   | UserNotFoundError                      | 401                                             |
| C6   | ReauthenticationEmailUnreachable       | 409 REAUTHENTICATION_EMAIL_UNREACHABLE          |

POST /auth/reauthenticate con `code`:

| Caso | El caso de uso                         | Respuesta                                       |
|------|----------------------------------------|-------------------------------------------------|
| R1   | vale                                   | 200 {expires_in: 300} y la marca (cookie)       |
| R2   | InvalidReauthenticationCodeError       | 400 INVALID_REAUTHENTICATION_CODE, sin marca    |
| R3   | AccountHasPasswordError                | 409 ACCOUNT_HAS_PASSWORD, sin marca             |
| R4   | ni `password` ni `code`, o los dos, o  | 422, sin llamar al caso de uso                  |
|      | cifras que no son 0-9                  |                                                 |
| R5   | UserNotFoundError                      | 401                                             |

POST /auth/apple/notifications:

| Caso | El caso de uso                         | Respuesta                                       |
|------|----------------------------------------|-------------------------------------------------|
| A1   | unlinked / recorded / ignored          | 200 {"status": "ok"}, siempre igual             |
| A2   | AvisoDeAppleInvalidoError              | 400 APPLE_NOTIFICATION_INVALID                  |
| A2b  | AvisoDeAppleNoComprobableError         | 503 APPLE_NOTIFICATION_UNAVAILABLE              |
| A3   | sin payload, o de más de 8 KB          | 422, sin llamar al caso de uso                  |
| A4   | Apple apagado                          | 404                                             |
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.config import settings as modulo_settings
from src.config.dependencies import (
    get_current_user,
    get_handle_apple_notification_use_case,
    get_reauthenticate_use_case,
    get_request_reauthentication_code_use_case,
)
from src.modules.user.application.dto.apple_dto import HandleAppleNotificationResponseDTO
from src.modules.user.application.dto.oauth_dto import RequestReauthenticationCodeResponseDTO
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.ports.notificaciones_de_apple_port import (
    AvisoDeAppleInvalidoError,
    AvisoDeAppleNoComprobableError,
)
from src.modules.user.application.use_cases.reauthenticate_use_case import (
    InvalidReauthenticationCodeError,
)
from src.modules.user.application.use_cases.request_reauthentication_code_use_case import (
    ReauthenticationCodeNotSentError,
    ReauthenticationEmailUnreachableError,
    ReauthenticationNeedsVerifiedEmailError,
)
from src.modules.user.domain.errors.user_errors import UserNotFoundError
from src.modules.user.domain.exceptions import AccountHasPasswordError
from src.modules.user.infrastructure.api.v1 import apple_notifications_routes, google_auth_routes
from src.modules.user.infrastructure.api.v1.codigos_de_reautenticacion import (
    TEXTOS_DE_LA_REAUTENTICACION,
)
from src.modules.user.infrastructure.security import reautenticacion
from tests.unit.modules.user.apple_de_prueba import cuenta

USUARIO = UserResponseDTO.model_validate(cuenta(con_contrasena=False))


@pytest.fixture
def apple_encendido(monkeypatch):
    monkeypatch.setattr(
        type(modulo_settings.settings), "apple_habilitado", property(lambda s: True)
    )


@pytest.fixture(autouse=True)
def sin_freno(monkeypatch):
    # El contador de seguridad en memoria, abierto: aquí se prueban las respuestas
    monkeypatch.setattr(google_auth_routes, "cabe_otro_cambio", lambda _user_id: True)


class _Caso:
    def __init__(self, resultado=None):
        self.resultado = resultado
        self.llamadas: list[tuple] = []

    async def execute(self, *args, **kwargs):
        self.llamadas.append((args, kwargs))
        if isinstance(self.resultado, Exception):
            raise self.resultado
        return self.resultado


def _devuelve(caso):
    """Un proveedor sin parámetros (FastAPI copiaría un valor por defecto)."""
    return lambda: caso


def _cliente(router, sustitutos: dict) -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/auth")
    app.dependency_overrides[get_current_user] = lambda: USUARIO
    for proveedor, caso in sustitutos.items():
        app.dependency_overrides[proveedor] = _devuelve(caso)
    return TestClient(app)


def _pide(caso) -> TestClient:
    return _cliente(google_auth_routes.router, {get_request_reauthentication_code_use_case: caso})


def _canjea(caso) -> TestClient:
    return _cliente(google_auth_routes.router, {get_reauthenticate_use_case: caso})


def _avisos(caso) -> TestClient:
    return _cliente(
        apple_notifications_routes.router, {get_handle_apple_notification_use_case: caso}
    )


def test_c1_request_code_answers_202_with_its_lifetime():
    """Given el código sale / When POST /reauthenticate/code / Then 202 con cuánto vale."""
    caso = _Caso(RequestReauthenticationCodeResponseDTO(message="Sent", expires_in=600))

    respuesta = _pide(caso).post("/api/v1/auth/reauthenticate/code")

    assert respuesta.status_code == 202, respuesta.text
    assert respuesta.json() == {"message": "Sent", "expires_in": 600}
    assert caso.llamadas[0][0] == (str(USUARIO.id),)


@pytest.mark.parametrize(
    ("error", "estado", "codigo"),
    [
        (AccountHasPasswordError("x"), 409, "ACCOUNT_HAS_PASSWORD"),
        (
            ReauthenticationNeedsVerifiedEmailError("x"),
            403,
            "REAUTHENTICATION_NEEDS_VERIFIED_EMAIL",
        ),
        (ReauthenticationCodeNotSentError("x"), 502, "REAUTHENTICATION_CODE_NOT_SENT"),
        (ReauthenticationEmailUnreachableError("x"), 409, "REAUTHENTICATION_EMAIL_UNREACHABLE"),
    ],
)
def test_c2_c4_request_code_refusals_carry_their_code_and_fixed_text(error, estado, codigo):
    """Given el caso de uso rechaza / When pide el código / Then su estado, código y texto fijo."""
    respuesta = _pide(_Caso(error)).post("/api/v1/auth/reauthenticate/code")

    assert respuesta.status_code == estado
    assert respuesta.json() == {
        "detail": TEXTOS_DE_LA_REAUTENTICACION[codigo],
        "error_code": codigo,
    }


def test_c5_request_code_for_a_gone_account_is_401():
    """Given la cuenta ya no está / When pide el código / Then 401."""
    respuesta = _pide(_Caso(UserNotFoundError("x"))).post("/api/v1/auth/reauthenticate/code")

    assert respuesta.status_code == 401


def test_r1_a_good_code_leaves_the_same_mark_as_the_password():
    """
    Given: El caso de uso acepta el código
    When: POST /reauthenticate con `code`
    Then: 200 {expires_in: 300} y la cookie de la marca, Path /api/v1/auth, httpOnly, Strict
    """
    caso = _Caso(None)

    respuesta = _canjea(caso).post("/api/v1/auth/reauthenticate", json={"code": "042137"})

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == {"expires_in": 300}
    (cookie,) = [
        c for c in respuesta.headers.get_list("set-cookie") if c.startswith(reautenticacion.COOKIE)
    ]
    assert "Path=/api/v1/auth" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie
    dto = caso.llamadas[0][0][0]
    assert (dto.code, dto.password) == ("042137", None)


@pytest.mark.parametrize(
    ("error", "estado", "codigo"),
    [
        (InvalidReauthenticationCodeError("x"), 400, "INVALID_REAUTHENTICATION_CODE"),
        (AccountHasPasswordError("x"), 409, "ACCOUNT_HAS_PASSWORD"),
    ],
)
def test_r2_r3_a_refused_code_leaves_no_mark(error, estado, codigo):
    """Given el caso de uso rechaza el código / When se canjea / Then su código y sin marca."""
    respuesta = _canjea(_Caso(error)).post("/api/v1/auth/reauthenticate", json={"code": "042137"})

    assert respuesta.status_code == estado
    assert respuesta.json()["error_code"] == codigo
    assert not any(
        c.startswith(reautenticacion.COOKIE) for c in respuesta.headers.get_list("set-cookie")
    )


@pytest.mark.parametrize(
    "cuerpo",
    [
        {},
        {"password": "x", "code": "042137"},
        {"code": "12345"},
        {"code": "abcdef"},
        # Cifras que no son ASCII (árabes, devanagari): solo 0-9 (L6)
        {"code": "٠٤٢١٣٧"},
        {"code": "०४२१३७"},
    ],
)
def test_r4_the_body_needs_exactly_one_confirmation(cuerpo):
    """Given ni uno, los dos o un código mal formado / When se canjea / Then 422."""
    caso = _Caso(None)

    respuesta = _canjea(caso).post("/api/v1/auth/reauthenticate", json=cuerpo)

    assert respuesta.status_code == 422
    assert caso.llamadas == []


@pytest.mark.parametrize(
    "resultado", ["deleted", "deletion_pending", "unlinked", "recorded", "ignored"]
)
def test_a1_any_valid_notification_answers_the_same_200(apple_encendido, resultado):
    """Given un aviso válido / When Apple lo manda / Then 200 {"status": "ok"}, sin decir qué."""
    caso = _Caso(HandleAppleNotificationResponseDTO(result=resultado))

    respuesta = _avisos(caso).post("/api/v1/auth/apple/notifications", json={"payload": "jwt"})

    assert respuesta.status_code == 200
    assert respuesta.json() == {"status": "ok"}
    assert caso.llamadas[0][0][0].payload == "jwt"


def test_a2b_a_notification_that_cannot_be_checked_now_is_503(apple_encendido):
    """Given las claves de Apple no disponibles / When llega un aviso / Then 503, Apple reenvía."""
    respuesta = _avisos(_Caso(AvisoDeAppleNoComprobableError("x"))).post(
        "/api/v1/auth/apple/notifications", json={"payload": "jwt"}
    )

    assert respuesta.status_code == 503
    assert respuesta.json() == {
        "detail": "The notification cannot be checked now. Try again later.",
        "error_code": "APPLE_NOTIFICATION_UNAVAILABLE",
    }


def test_a2_an_invalid_notification_is_400(apple_encendido):
    """Given un aviso que no vale / When llega / Then 400 APPLE_NOTIFICATION_INVALID."""
    respuesta = _avisos(_Caso(AvisoDeAppleInvalidoError("x"))).post(
        "/api/v1/auth/apple/notifications", json={"payload": "jwt"}
    )

    assert respuesta.status_code == 400
    assert respuesta.json() == {
        "detail": "Invalid Apple notification.",
        "error_code": "APPLE_NOTIFICATION_INVALID",
    }


@pytest.mark.parametrize("cuerpo", [{}, {"payload": ""}, {"payload": "x" * 8193}])
def test_a3_a_missing_or_oversized_payload_is_422(apple_encendido, cuerpo):
    """Given sin payload, vacío o de más de 8 KB / When llega / Then 422 sin atenderlo."""
    caso = _Caso(HandleAppleNotificationResponseDTO(result="ignored"))

    respuesta = _avisos(caso).post("/api/v1/auth/apple/notifications", json=cuerpo)

    assert respuesta.status_code == 422
    assert caso.llamadas == []


def test_a4_with_apple_off_the_route_is_404():
    """Given Apple apagado / When llega un aviso / Then 404, como sus otras rutas."""
    caso = _Caso(HandleAppleNotificationResponseDTO(result="ignored"))

    respuesta = _avisos(caso).post("/api/v1/auth/apple/notifications", json={"payload": "jwt"})

    assert respuesta.status_code == 404
    assert caso.llamadas == []


def test_l4_reauthenticating_a_gone_account_is_401():
    """Given la cuenta de la sesión ya no está / When POST /reauthenticate / Then 401."""
    respuesta = _canjea(_Caso(UserNotFoundError("x"))).post(
        "/api/v1/auth/reauthenticate", json={"code": "042137"}
    )

    assert respuesta.status_code == 401


def test_c6_the_unreachable_text_points_to_forwarding_or_the_mailbox():
    """
    Given: El texto fijo de REAUTHENTICATION_EMAIL_UNREACHABLE
    When: Se lee
    Then: Dice que active el reenvío o escriba a hola@comebackgolf.com, y no propone
          restablecer la contraseña (ese correo iría al mismo reenvío muerto)
    """
    texto = TEXTOS_DE_LA_REAUTENTICACION["REAUTHENTICATION_EMAIL_UNREACHABLE"]

    assert "forwarding back on" in texto and "hola@comebackgolf.com" in texto
    assert "password" not in texto.lower()
