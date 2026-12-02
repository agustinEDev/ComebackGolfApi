"""
Una cuenta borrada (anonimizada, 2 dic 2026, ADR-059) desaparece de la búsqueda, del
buscador por nombre o correo y del perfil público, como una desactivada.

| Caso | Situación                                         | Resultado                        |
|------|---------------------------------------------------|----------------------------------|
| V1   | buscar por «Jugador», «eliminado» o el nombre viejo | no sale                        |
| V2   | buscar por nombre completo o por el correo viejo  | no se encuentra                  |
| V3   | ver su perfil, siendo amigo de antes               | ProfileNotVisibleError (404)    |
"""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.modules.social.application.exceptions import ProfileNotVisibleError
from src.modules.social.application.use_cases.get_player_profile_use_case import (
    GetPlayerProfileUseCase,
)
from src.modules.social.domain.entities.friendship import Friendship
from src.modules.social.domain.value_objects.friendship_id import FriendshipId
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from src.modules.user.application.dto.user_dto import FindUserRequestDTO, SearchUsersRequestDTO
from src.modules.user.application.use_cases.find_user_use_case import FindUserUseCase
from src.modules.user.application.use_cases.search_users_use_case import SearchUsersUseCase
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import UserNotFoundError
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.asyncio


class _SinBloqueos:
    async def quienes_me_bloquearon(self, user_id):
        return set()

    async def me_bloqueo(self, user_id, other_id):
        return False

    def __getattr__(self, nombre):
        return AsyncMock(return_value=set())


async def _cuentas(uow: InMemoryUnitOfWork) -> tuple[User, User]:
    """Quien busca y una cuenta borrada que se llamaba Carlos Ruiz."""
    yo = User.create(
        first_name="Ana",
        last_name="Lopez",
        email_str="ana@test.com",
        plain_password="Secure!Pw2026x",
    )
    borrada = User.create(
        first_name="Carlos",
        last_name="Ruiz",
        email_str="carlos@test.com",
        plain_password="Secure!Pw2026x",
    )
    borrada.anonimiza(ahora_utc_sin_zona())
    async with uow:
        await uow.users.save(yo)
        await uow.users.save(borrada)
    return yo, borrada


@pytest.mark.parametrize("busqueda", ["Jugador", "eliminado", "Jugador eliminado", "Carlos"])
async def test_buscar_a_una_cuenta_anonimizada_no_la_devuelve(busqueda):
    """
    Given: Una cuenta anonimizada («Jugador eliminado», antes Carlos Ruiz)
    When: Otro busca por su nombre de ahora o el de antes
    Then: No sale
    """
    uow = InMemoryUnitOfWork()
    yo, _ = await _cuentas(uow)

    respuesta = await SearchUsersUseCase(uow, _SinBloqueos()).execute(
        SearchUsersRequestDTO(query=busqueda, viewer_id=str(yo.id.value))
    )

    assert respuesta.users == []


@pytest.mark.parametrize(
    "peticion",
    [{"full_name": "Jugador eliminado"}, {"email": "carlos@test.com"}],
)
async def test_buscar_por_nombre_completo_o_correo_no_la_encuentra(peticion):
    """
    Given: Una cuenta anonimizada
    When: Se busca por «Jugador eliminado» o por su correo de antes
    Then: UserNotFoundError, como una que no existe
    """
    uow = InMemoryUnitOfWork()
    yo, _ = await _cuentas(uow)

    with pytest.raises(UserNotFoundError):
        await FindUserUseCase(uow, _SinBloqueos()).execute(
            FindUserRequestDTO(**peticion), viewer_id=yo.id
        )


async def test_ver_el_perfil_de_una_cuenta_anonimizada_da_no_visible():
    """
    Given: Una cuenta anonimizada que era amiga de quien mira (la amistad se queda aquí
           a propósito: el borrado real la borra, pero el perfil no depende de eso)
    When: Pide su perfil
    Then: ProfileNotVisibleError: la ruta da 404, como si no existiera
    """
    uow, social = InMemoryUnitOfWork(), InMemorySocialUnitOfWork()
    yo, borrada = await _cuentas(uow)
    amistad = Friendship.create(
        id=FriendshipId(uuid4()), requester_id=yo.id, addressee_id=borrada.id
    )
    amistad.accept()
    async with social:
        await social.friendships.add(amistad)

    with pytest.raises(ProfileNotVisibleError):
        await GetPlayerProfileUseCase(social, uow, AsyncMock()).execute(
            str(yo.id.value), str(borrada.id.value)
        )
