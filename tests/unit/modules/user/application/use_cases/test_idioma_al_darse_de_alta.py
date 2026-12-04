"""
El idioma de la web al darse de alta (ADR-064), en los tres caminos que crean una cuenta:
el registro con correo, Google y Apple.

| Caso | Situación                                          | Resultado                       |
|------|----------------------------------------------------|---------------------------------|
| I1   | alta con «en» (o «es-ES»)                          | la cuenta, en ese idioma        |
| I2   | alta con un idioma que no se entiende («fr», 7)    | alta sin idioma, sin fallar     |
| I3   | alta sin idioma                                    | sin idioma                      |
| I4   | entrar con Google o Apple en una cuenta que existe | su idioma no cambia             |
| I5   | la respuesta del alta                              | lleva `language` y `time_zone`  |
| I6   | Google se queda una cuenta sin verificar de otro   | su idioma; sin la zona de antes |
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.dto.apple_dto import (
    AppleNativeLoginRequestDTO,
    AppleNativeRequestDTO,
    AppleTicketLoginRequestDTO,
    AppleTicketRequestDTO,
)
from src.modules.user.application.dto.device_dto import RegisterDeviceResponseDTO
from src.modules.user.application.dto.oauth_dto import GoogleLoginRequestDTO
from src.modules.user.application.dto.user_dto import RegisterUserRequestDTO
from src.modules.user.application.ports.google_oauth_service_interface import GoogleUserInfo
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.use_cases.apple_login_use_case import AppleLoginUseCase
from src.modules.user.application.use_cases.google_login_use_case import GoogleLoginUseCase
from src.modules.user.application.use_cases.register_user_use_case import RegisterUserUseCase
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.email import Email
from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.time_zone import TimeZone
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.infrastructure.security.security_audit_logger import SecurityAuditLogger
from src.shared.infrastructure.security.jwt_handler import JWTTokenService
from tests.unit.modules.user.apple_de_prueba import NONCE, AppleFalso, cifrado, sello

pytestmark = pytest.mark.asyncio


def _dispositivo() -> AsyncMock:
    dispositivo = AsyncMock()
    dispositivo.execute.return_value = RegisterDeviceResponseDTO(
        device_id="550e8400-e29b-41d4-a716-446655440099",
        is_new_device=True,
        message="New device registered",
    )
    return dispositivo


async def _idioma(uow: InMemoryUnitOfWork, correo: str) -> Language | None:
    async with uow:
        user = await uow.users.find_by_email(Email(correo))
    assert user is not None
    return user.language


# --- Registro con correo ---


async def _registra(language: object = None, omitir: bool = False):
    uow = InMemoryUnitOfWork()
    paises = AsyncMock()
    paises.exists.return_value = True
    datos = {
        "accept_terms": True,
        "email": "ana@example.com",
        "password": "V@l1dP@ss123!",
        "first_name": "Ana",
        "last_name": "Pérez",
    }
    if not omitir:
        datos["language"] = language
    caso = RegisterUserUseCase(uow, paises, security_audit=MagicMock())
    respuesta = await caso.execute(RegisterUserRequestDTO(**datos))
    return uow, respuesta


@pytest.mark.parametrize(
    ("enviado", "guardado"), [("en", Language.EN), ("es-ES", Language.ES), ("EN", Language.EN)]
)
async def test_register_with_web_language_stores_it(enviado, guardado):
    """
    Given: Un registro con la web en ese idioma (I1)
    When: Se da de alta
    Then: La cuenta queda en ese idioma, y la respuesta lo dice (I5), sin zona
    """
    uow, respuesta = await _registra(enviado)

    assert await _idioma(uow, "ana@example.com") is guardado
    assert respuesta.language == guardado.value
    assert respuesta.time_zone is None


@pytest.mark.parametrize("enviado", ["fr", "", 7, "x" * 100, None])
async def test_register_with_unknown_language_signs_up_without_language(enviado):
    """
    Given: Un registro con un idioma que no se entiende (I2)
    When: Se da de alta
    Then: El alta sale igual, sin idioma
    """
    uow, respuesta = await _registra(enviado)

    assert await _idioma(uow, "ana@example.com") is None
    assert respuesta.language is None


async def test_register_without_language_has_none():
    """Given un registro sin el campo / When se da de alta / Then sin idioma (I3)."""
    uow, _ = await _registra(omitir=True)

    assert await _idioma(uow, "ana@example.com") is None


# --- Google ---


def _google(uow: InMemoryUnitOfWork) -> tuple[GoogleLoginUseCase, AsyncMock]:
    servicio = AsyncMock()
    servicio.exchange_code_for_user_info.return_value = GoogleUserInfo(
        google_user_id="google-id-12345",
        email="oauth@example.com",
        first_name="Google",
        last_name="User",
        email_verified=True,
        picture_url=None,
    )
    caso = GoogleLoginUseCase(
        uow=uow,
        token_service=JWTTokenService(),
        google_oauth_service=servicio,
        register_device_use_case=_dispositivo(),
        aviso_de_nuevo_inicio=AsyncMock(),
        security_audit=SecurityAuditLogger(),
        email_service=AsyncMock(),
    )
    return caso, servicio


def _con_google(language: object) -> GoogleLoginRequestDTO:
    return GoogleLoginRequestDTO(
        authorization_code="code", code_verifier="v" * 43, language=language
    )


async def test_google_sign_up_stores_the_web_language():
    """Given un alta con Google y la web en inglés / When entra / Then en inglés (I1)."""
    uow = InMemoryUnitOfWork()
    caso, _ = _google(uow)

    respuesta = await caso.execute(_con_google("en"))

    assert respuesta.is_new_user
    assert await _idioma(uow, "oauth@example.com") is Language.EN
    assert respuesta.user.language == "en"


async def test_google_sign_up_with_unknown_language_has_none():
    """Given un alta con Google y un idioma raro / When entra / Then sin idioma (I2)."""
    uow = InMemoryUnitOfWork()
    caso, _ = _google(uow)

    await caso.execute(_con_google("klingon"))

    assert await _idioma(uow, "oauth@example.com") is None


async def test_google_login_into_existing_account_keeps_its_language():
    """
    Given: Una cuenta creada con Google en español
    When: Vuelve a entrar con la web en inglés
    Then: Sigue en español: solo el alta lo guarda (I4)
    """
    uow = InMemoryUnitOfWork()
    caso, _ = _google(uow)
    await caso.execute(_con_google("es"))

    respuesta = await caso.execute(_con_google("en"))

    assert not respuesta.is_new_user
    assert await _idioma(uow, "oauth@example.com") is Language.ES


# --- Apple ---


def _apple(uow: InMemoryUnitOfWork, apple: AppleFalso) -> AppleLoginUseCase:
    return AppleLoginUseCase(
        uow,
        JWTTokenService(),
        apple,
        sello(),
        _dispositivo(),
        AsyncMock(),
        security_audit=SecurityAuditLogger(),
        email_service=AsyncMock(),
        cifrado=cifrado(),
        revocaciones=IntentaLasRevocaciones(uow, apple, cifrado()),
    )


def _con_apple(language: object) -> AppleNativeLoginRequestDTO:
    return AppleNativeLoginRequestDTO(authorization_code="n-1", nonce=NONCE, language=language)


async def test_apple_sign_up_stores_the_web_language():
    """Given un alta con Apple y la web en inglés / When entra / Then en inglés (I1)."""
    uow = InMemoryUnitOfWork()

    respuesta = await _apple(uow, AppleFalso()).execute(_con_apple("en-GB"))

    assert respuesta.is_new_user
    assert await _idioma(uow, "ana@example.com") is Language.EN


async def test_apple_sign_up_with_unknown_language_has_none():
    """Given un alta con Apple y un idioma raro / When entra / Then sin idioma (I2)."""
    uow = InMemoryUnitOfWork()

    await _apple(uow, AppleFalso()).execute(_con_apple(["en"]))

    assert await _idioma(uow, "ana@example.com") is None


async def test_apple_login_into_existing_account_keeps_its_language():
    """
    Given: Una cuenta creada con Apple en inglés
    When: Vuelve a entrar con la web en español
    Then: Sigue en inglés (I4)
    """
    uow = InMemoryUnitOfWork()
    apple = AppleFalso()
    await _apple(uow, apple).execute(_con_apple("en"))

    respuesta = await _apple(uow, apple).execute(_con_apple("es"))

    assert not respuesta.is_new_user
    async with uow:
        cuentas = list(uow.users._users.values())
    assert [c.language for c in cuentas] == [Language.EN]
    assert UserId(str(respuesta.user.id)) == cuentas[0].id


async def test_apple_login_with_a_link_body_creates_the_account_without_language():
    """
    Given: Un cuerpo sin idioma (el de vincular, que no lo lleva)
    When: Llega al caso de uso de entrar y crea la cuenta
    Then: Sin idioma, sin fallar
    """
    uow = InMemoryUnitOfWork()

    respuesta = await _apple(uow, AppleFalso()).execute(
        AppleNativeRequestDTO(authorization_code="n-1", nonce=NONCE)
    )

    assert respuesta.is_new_user
    assert await _idioma(uow, "ana@example.com") is None


async def test_apple_link_bodies_do_not_carry_language():
    """Given los cuerpos de vincular / Then su esquema no tiene `language` (solo entrar)."""
    for cuerpo in (AppleTicketRequestDTO, AppleNativeRequestDTO):
        assert "language" not in cuerpo.model_json_schema()["properties"]
    for cuerpo in (AppleTicketLoginRequestDTO, AppleNativeLoginRequestDTO):
        assert "language" in cuerpo.model_json_schema()["properties"]


async def test_google_claiming_an_unverified_account_takes_its_language_and_drops_the_zone():
    """
    Given: Una cuenta SIN verificar con el correo de Google, creada por otro en español y
           con la zona de México
    When: Entra con Google (que verificó el correo) y la web en inglés (I6)
    Then: Se la queda: en inglés y sin la zona de quien la creó
    """
    uow = InMemoryUnitOfWork()
    otra = User.create(
        first_name="Otra",
        last_name="Persona",
        email_str="oauth@example.com",
        plain_password="SecureP@ssw0rd123!",
        language=Language.ES,
    )
    otra.update_preferences(time_zone=TimeZone("America/Mexico_City"))
    async with uow:
        await uow.users.save(otra)
    caso, _ = _google(uow)

    respuesta = await caso.execute(_con_google("en"))

    assert not respuesta.is_new_user
    async with uow:
        guardada = await uow.users.find_by_id(otra.id)
    assert guardada is not None
    assert (guardada.language, guardada.time_zone) == (Language.EN, None)
