"""
Cambiar las preferencias de la propia cuenta (ADR-064, `PATCH /users/me/preferences`).

| Caso | Petición                                 | Resultado                                  |
|------|------------------------------------------|--------------------------------------------|
| U1   | idioma y zona                            | las dos guardadas y devueltas              |
| U2   | solo la zona                             | cambia la zona; el idioma sigue            |
| U3   | solo el idioma                           | cambia el idioma; la zona sigue            |
| U4   | ninguna                                  | ValueError, nada guardado                  |
| U5   | sola, una zona que zoneinfo no conoce    | InvalidTimeZoneError, nada guardado        |
| U5b  | idioma válido y zona desconocida         | el idioma se guarda; la zona se ignora     |
| U6   | un idioma que no es es/en                | InvalidLanguageError, nada guardado        |
| U7   | cuenta que no existe o está anonimizada  | UserNotFoundError                          |
"""

from datetime import timedelta

import pytest

from src.modules.user.application.dto.preferences_dto import UpdateMyPreferencesRequestDTO
from src.modules.user.application.use_cases.update_my_preferences_use_case import (
    UpdateMyPreferencesUseCase,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import UserNotFoundError
from src.modules.user.domain.value_objects.language import InvalidLanguageError, Language
from src.modules.user.domain.value_objects.time_zone import InvalidTimeZoneError, TimeZone
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.asyncio


async def _escena(language: Language | None = Language.ES, zona: str | None = None):
    uow = InMemoryUnitOfWork()
    user = User.create(
        first_name="Ana",
        last_name="Pérez",
        email_str="ana@example.com",
        plain_password="SecureP@ssw0rd123!",
        language=language,
    )
    if zona:
        user.update_preferences(time_zone=TimeZone(zona))
    async with uow:
        await uow.users.save(user)
    return uow, user


async def _guardado(uow, user) -> User:
    async with uow:
        guardado = await uow.users.find_by_id(user.id)
    assert guardado is not None
    return guardado


def _pide(user: User, **cambios) -> UpdateMyPreferencesRequestDTO:
    # Sin validar (model_construct): el caso de uso no se fía de que llegue validado
    return UpdateMyPreferencesRequestDTO.model_construct(user_id=str(user.id.value), **cambios)


async def test_execute_language_and_time_zone_stores_and_returns_both():
    """Given una cuenta en español / When pide inglés y México / Then las dos (U1)."""
    uow, user = await _escena()

    respuesta = await UpdateMyPreferencesUseCase(uow).execute(
        _pide(user, language="en", time_zone="America/Mexico_City")
    )

    assert (respuesta.language, respuesta.time_zone) == ("en", "America/Mexico_City")
    guardado = await _guardado(uow, user)
    assert guardado.language is Language.EN
    assert guardado.time_zone == TimeZone("America/Mexico_City")


async def test_execute_only_time_zone_keeps_the_language():
    """Given una cuenta en español / When pide solo una zona / Then el idioma sigue (U2)."""
    uow, user = await _escena()

    respuesta = await UpdateMyPreferencesUseCase(uow).execute(
        _pide(user, language=None, time_zone="Asia/Tokyo")
    )

    assert (respuesta.language, respuesta.time_zone) == ("es", "Asia/Tokyo")


async def test_execute_only_language_keeps_the_time_zone():
    """Given una cuenta con zona / When pide solo el idioma / Then la zona sigue (U3)."""
    uow, user = await _escena(language=None, zona="Asia/Tokyo")

    respuesta = await UpdateMyPreferencesUseCase(uow).execute(
        _pide(user, language="en", time_zone=None)
    )

    assert (respuesta.language, respuesta.time_zone) == ("en", "Asia/Tokyo")


async def test_execute_without_any_preference_raises_and_saves_nothing():
    """Given una cuenta / When no pide ninguna / Then ValueError, nada cambia (U4)."""
    uow, user = await _escena()
    antes = (await _guardado(uow, user)).updated_at

    with pytest.raises(ValueError, match="At least one"):
        await UpdateMyPreferencesUseCase(uow).execute(_pide(user, language=None, time_zone=None))

    assert (await _guardado(uow, user)).updated_at == antes


@pytest.mark.parametrize(
    ("cambios", "error"),
    [
        ({"language": None, "time_zone": "Europe/Atlantis"}, InvalidTimeZoneError),
        ({"language": None, "time_zone": "europe/madrid"}, InvalidTimeZoneError),
        ({"language": "fr", "time_zone": None}, InvalidLanguageError),
    ],
)
async def test_execute_invalid_value_raises_and_saves_nothing(cambios, error):
    """
    Given: Una cuenta en español sin zona
    When: Pide una zona que no existe o un idioma que no es es/en (U5, U6), aunque el
          caso de uso lo reciba sin validar (model_construct)
    Then: El error del dominio, y nada guardado (tampoco lo que sí valía)
    """
    uow, user = await _escena()

    with pytest.raises(error):
        await UpdateMyPreferencesUseCase(uow).execute(_pide(user, **cambios))

    guardado = await _guardado(uow, user)
    assert guardado.language is Language.ES
    assert guardado.time_zone is None


async def test_execute_unknown_user_raises_not_found():
    """Given ninguna cuenta con ese id / When pide un cambio / Then UserNotFoundError (U7)."""
    uow = InMemoryUnitOfWork()

    with pytest.raises(UserNotFoundError):
        await UpdateMyPreferencesUseCase(uow).execute(
            UpdateMyPreferencesRequestDTO(user_id=str(UserId.generate().value), language="en")
        )


async def test_execute_anonymized_user_raises_not_found():
    """Given una cuenta borrada / When pide un cambio / Then UserNotFoundError (U7)."""
    uow, user = await _escena()
    user.anonimiza(ahora_utc_sin_zona() - timedelta(minutes=1))
    async with uow:
        await uow.users.save(user)

    with pytest.raises(UserNotFoundError):
        await UpdateMyPreferencesUseCase(uow).execute(_pide(user, language="en", time_zone=None))


@pytest.mark.parametrize("zona", ["Europe/Atlantis", "europe/madrid"])
async def test_execute_unknown_zone_with_a_language_keeps_the_language(zona):
    """
    Given: Una cuenta en español con la zona de Tokio
    When: Pide inglés con una zona que no se conoce (U5b)
    Then: Se guarda el inglés; la zona se ignora y sigue la de Tokio
    """
    uow, user = await _escena(zona="Asia/Tokyo")

    respuesta = await UpdateMyPreferencesUseCase(uow).execute(
        _pide(user, language="en", time_zone=zona)
    )

    assert (respuesta.language, respuesta.time_zone) == ("en", "Asia/Tokyo")
    guardado = await _guardado(uow, user)
    assert guardado.language is Language.EN
    assert guardado.time_zone == TimeZone("Asia/Tokyo")
