"""
Las rutas de Apple (ADR-060), con el router montado solo y los casos de uso falsos: cada
rechazo con su código y su texto fijo (nunca el de la excepción); las cookies de sesión al
entrar; la marca de contraseña gastada al vincular y desvincular; 404 con Apple apagado.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.config import settings as modulo_settings
from src.config.dependencies import (
    get_apple_login_use_case,
    get_current_user,
    get_link_apple_account_use_case,
    get_unlink_apple_account_use_case,
)
from src.modules.user.application.dto.apple_dto import (
    AppleLoginResponseDTO,
    AppleNativeRequestDTO,
    LinkAppleAccountResponseDTO,
    UnlinkAppleAccountResponseDTO,
)
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.use_cases.apple_login_use_case import (
    AppleAccountLinkedToAnotherAppleError,
    AppleAuthFailedError,
    AppleEmailMissingError,
    AppleEmailNotVerifiedError,
)
from src.modules.user.application.use_cases.link_apple_account_use_case import (
    AppleAlreadyLinkedError,
    AppleAlreadyLinkedToAnotherAccountError,
    AppleLinkNeedsVerifiedEmailError,
    ReauthenticationRequiredError,
)
from src.modules.user.application.use_cases.unlink_apple_account_use_case import (
    AppleNotLinkedError,
    AppleOnlySignInMethodError,
)
from src.modules.user.domain.exceptions import AccountDeactivatedException
from src.modules.user.infrastructure.api.v1.apple_auth_routes import TEXTOS_DE_APPLE, router
from src.modules.user.infrastructure.security import reautenticacion
from tests.unit.modules.user.apple_de_prueba import NONCE, cuenta

USUARIO = UserResponseDTO.model_validate(cuenta())
TICKET = {"ticket": "t", "nonce": NONCE}
NATIVO = {"authorization_code": "c", "nonce": NONCE, "given_name": "Ana"}


@pytest.fixture(autouse=True)
def apple_encendido(monkeypatch):
    monkeypatch.setattr(
        type(modulo_settings.settings), "apple_habilitado", property(lambda s: True)
    )


class _Caso:
    """Un caso de uso que lanza lo que se le diga o devuelve lo que se le diga, y apunta."""

    def __init__(self, resultado):
        self.resultado = resultado
        self.llamadas: list[tuple] = []

    async def execute(self, *args, **kwargs):
        self.llamadas.append((args, kwargs))
        if isinstance(self.resultado, Exception):
            raise self.resultado
        return self.resultado


def _sesion(name_missing=False) -> AppleLoginResponseDTO:
    return AppleLoginResponseDTO(
        access_token="acc",
        refresh_token="ref",
        csrf_token="csrf",
        user=USUARIO,
        is_new_user=True,
        device_id="550e8400-e29b-41d4-a716-446655440099",
        name_missing=name_missing,
    )


def _devuelve(caso):
    """Un proveedor sin parámetros (FastAPI copiaría un valor por defecto)."""
    return lambda: caso


def _cliente(**casos) -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/auth")
    app.dependency_overrides[get_current_user] = lambda: USUARIO
    proveedores = {
        "login": get_apple_login_use_case,
        "link": get_link_apple_account_use_case,
        "unlink": get_unlink_apple_account_use_case,
    }
    for nombre, caso in casos.items():
        app.dependency_overrides[proveedores[nombre]] = _devuelve(caso)
    return TestClient(app)


@pytest.mark.parametrize("ruta,cuerpo", [("/apple", TICKET), ("/apple/native", NATIVO)])
def test_login_ok_sets_session_cookies_and_returns_name_missing(ruta, cuerpo):
    """
    Given: El caso de uso da una sesión para una cuenta sin nombre
    When: POST /apple (o /apple/native)
    Then: 200, cookies de sesión, CSRF y dispositivo; name_missing; los tokens no en el cuerpo
    """
    caso = _Caso(_sesion(name_missing=True))

    respuesta = _cliente(login=caso).post(f"/api/v1/auth{ruta}", json=cuerpo)

    assert respuesta.status_code == 200, respuesta.text
    cuerpo_json = respuesta.json()
    assert cuerpo_json["name_missing"] is True
    assert "access_token" not in cuerpo_json and "refresh_token" not in cuerpo_json
    cookies = respuesta.headers.get_list("set-cookie")
    for nombre in ("access_token", "refresh_token", "csrf_token"):
        assert any(c.startswith(f"{nombre}=") for c in cookies), nombre


def test_login_native_passes_the_native_body_to_the_use_case():
    """
    Given: La hoja nativa
    When: POST /apple/native
    Then: El caso de uso recibe el cuerpo nativo (código, nonce y nombre)
    """
    caso = _Caso(_sesion())

    _cliente(login=caso).post("/api/v1/auth/apple/native", json=NATIVO)

    peticion = caso.llamadas[0][0][0]
    assert isinstance(peticion, AppleNativeRequestDTO)
    assert (peticion.authorization_code, peticion.nonce, peticion.given_name) == ("c", NONCE, "Ana")


@pytest.mark.parametrize(
    ("error", "estado", "codigo"),
    [
        (AppleAuthFailedError("interno"), 400, "APPLE_AUTH_FAILED"),
        (ValueError("interno"), 400, "APPLE_AUTH_FAILED"),
        (AppleEmailMissingError("interno"), 400, "APPLE_EMAIL_MISSING"),
        (AppleEmailNotVerifiedError("interno"), 400, "APPLE_EMAIL_NOT_VERIFIED"),
        (
            AppleAccountLinkedToAnotherAppleError("interno"),
            409,
            "APPLE_ACCOUNT_LINKED_TO_ANOTHER_APPLE",
        ),
        (AccountDeactivatedException(), 403, "ACCOUNT_DEACTIVATED"),
    ],
)
def test_login_rejection_returns_its_code_with_fixed_text(error, estado, codigo):
    """
    Given: El caso de uso rechaza
    When: POST /apple
    Then: Su estado, su error_code y el texto fijo; nunca el mensaje interno
    """
    respuesta = _cliente(login=_Caso(error)).post("/api/v1/auth/apple", json=TICKET)

    assert respuesta.status_code == estado
    assert respuesta.json() == {"detail": TEXTOS_DE_APPLE[codigo], "error_code": codigo}
    assert "set-cookie" not in respuesta.headers


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"ticket": "t"},
        {"ticket": "t", "nonce": "corto"},
        {"ticket": "t", "nonce": "n" * 129},
        {"ticket": "t", "nonce": "con espacio en el nonce"},
        {"ticket": "", "nonce": NONCE},
        {"ticket": "t" * 2101, "nonce": NONCE},
    ],
)
def test_login_with_malformed_body_answers_422_without_calling(cuerpo):
    """
    Given: Un cuerpo sin nonce, con un nonce o un ticket fuera de forma
    When: POST /apple
    Then: 422, sin llegar al caso de uso
    """
    caso = _Caso(_sesion())

    assert _cliente(login=caso).post("/api/v1/auth/apple", json=cuerpo).status_code == 422
    assert caso.llamadas == []


@pytest.mark.parametrize(
    ("error", "estado", "codigo"),
    [
        (AppleLinkNeedsVerifiedEmailError("i"), 403, "APPLE_LINK_NEEDS_VERIFIED_EMAIL"),
        (AppleAlreadyLinkedError("i"), 409, "APPLE_ALREADY_LINKED"),
        (
            AppleAlreadyLinkedToAnotherAccountError("i"),
            409,
            "APPLE_ALREADY_LINKED_TO_ANOTHER_ACCOUNT",
        ),
        (AppleEmailMissingError("i"), 400, "APPLE_EMAIL_MISSING"),
        (AppleAuthFailedError("i"), 400, "APPLE_AUTH_FAILED"),
        (ReauthenticationRequiredError("i"), 403, "REAUTHENTICATION_REQUIRED"),
    ],
)
@pytest.mark.parametrize("ruta,cuerpo", [("/apple/link", TICKET), ("/apple/native/link", NATIVO)])
def test_link_rejection_returns_its_code(error, estado, codigo, ruta, cuerpo):
    """
    Given: El caso de uso de vincular rechaza
    When: POST /apple/link (o /apple/native/link)
    Then: Su estado y su error_code
    """
    respuesta = _cliente(link=_Caso(error)).post(f"/api/v1/auth{ruta}", json=cuerpo)

    assert respuesta.status_code == estado
    assert respuesta.json()["error_code"] == codigo


def test_link_spends_a_valid_mark_and_deletes_the_cookie():
    """
    Given: La marca de contraseña válida del usuario
    When: POST /apple/link
    Then: El caso de uso recibe reautenticado=True; 200 y la cookie se borra; la marca
          ya no vale otra vez
    """
    marca = reautenticacion.emite(str(USUARIO.id))
    caso = _Caso(
        LinkAppleAccountResponseDTO(message="ok", provider="apple", provider_email="a@b.c")
    )
    cliente = _cliente(link=caso)
    cliente.cookies.set(reautenticacion.COOKIE, marca)

    respuesta = cliente.post("/api/v1/auth/apple/link", json=TICKET)

    assert respuesta.status_code == 200
    assert caso.llamadas[0][1] == {"reautenticado": True}
    assert any(
        c.startswith(f"{reautenticacion.COOKIE}=") and "Max-Age=0" in c
        for c in respuesta.headers.get_list("set-cookie")
    )
    assert reautenticacion.gasta_si_vale(marca, str(USUARIO.id)) is False


def test_link_without_mark_passes_reautenticado_false():
    """
    Given: Sin la marca
    When: POST /apple/link
    Then: El caso de uso recibe reautenticado=False
    """
    caso = _Caso(ReauthenticationRequiredError("i"))

    _cliente(link=caso).post("/api/v1/auth/apple/link", json=TICKET)

    assert caso.llamadas[0][1] == {"reautenticado": False}


def test_unlink_with_valid_mark_unlinks_and_deletes_the_cookie():
    """
    Given: La marca válida
    When: DELETE /apple/unlink
    Then: 200, reautenticado=True con el usuario de la sesión, y la cookie se borra
    """
    caso = _Caso(UnlinkAppleAccountResponseDTO(message="ok", provider="apple"))
    cliente = _cliente(unlink=caso)
    cliente.cookies.set(reautenticacion.COOKIE, reautenticacion.emite(str(USUARIO.id)))

    respuesta = cliente.delete("/api/v1/auth/apple/unlink")

    assert respuesta.status_code == 200
    args, kwargs = caso.llamadas[0]
    assert kwargs == {"reautenticado": True}
    assert args[0].user_id == str(USUARIO.id)
    assert any("Max-Age=0" in c for c in respuesta.headers.get_list("set-cookie"))


def test_unlink_with_mark_of_another_user_is_not_reauthenticated():
    """
    Given: Una marca de otro usuario
    When: DELETE /apple/unlink
    Then: reautenticado=False
    """
    caso = _Caso(ReauthenticationRequiredError("i"))
    cliente = _cliente(unlink=caso)
    cliente.cookies.set(reautenticacion.COOKIE, reautenticacion.emite("otro-usuario"))

    respuesta = cliente.delete("/api/v1/auth/apple/unlink")

    assert caso.llamadas[0][1] == {"reautenticado": False}
    assert (respuesta.status_code, respuesta.json()["error_code"]) == (
        403,
        "REAUTHENTICATION_REQUIRED",
    )


@pytest.mark.parametrize(
    ("error", "estado", "codigo"),
    [
        (AppleNotLinkedError("i"), 400, "APPLE_NOT_LINKED"),
        (ValueError("User not found"), 400, "APPLE_NOT_LINKED"),
        (AppleOnlySignInMethodError("i"), 409, "APPLE_ONLY_SIGN_IN_METHOD"),
    ],
)
def test_unlink_rejection_returns_its_code(error, estado, codigo):
    """
    Given: El caso de uso de desvincular rechaza
    When: DELETE /apple/unlink
    Then: Su estado, su código y el texto fijo
    """
    respuesta = _cliente(unlink=_Caso(error)).delete("/api/v1/auth/apple/unlink")

    assert respuesta.status_code == estado
    assert respuesta.json() == {"detail": TEXTOS_DE_APPLE[codigo], "error_code": codigo}


@pytest.mark.parametrize(
    ("metodo", "ruta", "cuerpo"),
    [
        ("post", "/apple", TICKET),
        ("post", "/apple/native", NATIVO),
        ("post", "/apple/link", TICKET),
        ("post", "/apple/native/link", NATIVO),
        ("delete", "/apple/unlink", None),
    ],
)
def test_every_apple_route_with_apple_disabled_answers_404(monkeypatch, metodo, ruta, cuerpo):
    """
    Given: Apple apagado
    When: Cualquier ruta de Apple
    Then: 404, sin llegar al caso de uso
    """
    monkeypatch.setattr(
        type(modulo_settings.settings), "apple_habilitado", property(lambda s: False)
    )
    caso = _Caso(_sesion())
    cliente = _cliente(login=caso, link=caso, unlink=caso)

    respuesta = cliente.request(metodo.upper(), f"/api/v1/auth{ruta}", json=cuerpo)

    assert respuesta.status_code == 404
    assert caso.llamadas == []


@pytest.mark.parametrize(
    ("contenido", "estado"),
    [('{"ticket": ', 422), ('{"ticket": "t"}', 404)],
    ids=["json roto: 422 antes", "json valido sin nonce: 404"],
)
def test_malformed_body_with_apple_disabled_pins_current_order(monkeypatch, contenido, estado):
    """
    Given: Apple apagado y un cuerpo mal formado
    When: POST /apple
    Then: Un cuerpo que no es JSON da 422 (FastAPI lo lee antes de la guarda del router);
          uno JSON que no cumple el esquema, el 404 de la guarda. Fijado tal cual
    """
    monkeypatch.setattr(
        type(modulo_settings.settings), "apple_habilitado", property(lambda s: False)
    )
    caso = _Caso(_sesion())

    respuesta = _cliente(login=caso).post(
        "/api/v1/auth/apple", content=contenido, headers={"Content-Type": "application/json"}
    )

    assert respuesta.status_code == estado
    assert caso.llamadas == []


@pytest.mark.parametrize(
    ("token", "estado"),
    [("t" * 4096, 200), ("t" * 4097, 422), ("", 422)],
    ids=["tope", "+1", "vacio"],
)
def test_native_identity_token_is_optional_and_capped(token, estado):
    """
    Given: El identity_token de la hoja nativa (opcional, hasta 4096)
    When: POST /apple/native
    Then: En el tope pasa al caso de uso; por encima o vacío, 422
    """
    caso = _Caso(_sesion())

    respuesta = _cliente(login=caso).post(
        "/api/v1/auth/apple/native", json={**NATIVO, "identity_token": token}
    )

    assert respuesta.status_code == estado
    if estado == 200:
        assert caso.llamadas[0][0][0].identity_token == token


def test_link_with_old_spent_mark_and_new_valid_mark_is_reauthenticated():
    """
    Given: La cabecera Cookie con la marca de la ruta de antes (ya gastada) y la nueva
    When: POST /apple/link
    Then: El caso de uso recibe reautenticado=True: la vieja no tapa la nueva (revisor L4)
    """
    vieja = reautenticacion.emite(str(USUARIO.id))
    reautenticacion.gasta_si_vale(vieja, str(USUARIO.id))
    nueva = reautenticacion.emite(str(USUARIO.id))
    caso = _Caso(
        LinkAppleAccountResponseDTO(message="ok", provider="apple", provider_email="a@b.c")
    )

    _cliente(link=caso).post(
        "/api/v1/auth/apple/link",
        json=TICKET,
        headers={"Cookie": f"{reautenticacion.COOKIE}={vieja}; {reautenticacion.COOKIE}={nueva}"},
    )

    assert caso.llamadas[0][1] == {"reautenticado": True}
