"""
Pedir amistad y bloquear con cuentas activas, bloqueadas antes que la amistad (revisión del
2 dic 2026, ADR-059).

El borrado bloquea la cuenta (FOR UPDATE) y luego borra sus amistades: quien escribe una
amistad bloquea antes las cuentas (FOR KEY SHARE) y luego la fila de la amistad. En otro
orden, los dos se esperarían en cruz.

| Caso | Situación                                          | Resultado                        |
|------|----------------------------------------------------|----------------------------------|
| F1   | pedir amistad a una cuenta desactivada o borrada   | AddresseeNotFoundError (404)     |
| F2   | pedir amistad con la cuenta propia ya inactiva     | AccountNoLongerActiveError (401) |
| F3   | pedir amistad: orden de los bloqueos               | cuentas antes que la amistad     |
| B1   | bloquear a una cuenta desactivada o borrada        | AddresseeNotFoundError (404)     |
| B2   | bloquear con la cuenta propia ya inactiva          | AccountNoLongerActiveError (401) |
| B3   | bloquear: orden de los bloqueos                    | cuentas antes que la amistad     |
"""

from unittest.mock import AsyncMock

import pytest

from src.modules.social.application.dto.friendship_dto import SendFriendRequestRequestDTO
from src.modules.social.application.exceptions import AddresseeNotFoundError
from src.modules.social.application.use_cases.block_user_use_case import BlockUserUseCase
from src.modules.social.application.use_cases.send_friend_request_use_case import (
    SendFriendRequestUseCase,
)
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import AccountNoLongerActiveError
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.asyncio


class _Escenario:
    def __init__(self) -> None:
        self.social = InMemorySocialUnitOfWork()
        self.users = InMemoryUnitOfWork()
        self.orden: list[str] = []

    async def cuenta(self, nombre: str, como: str = "activa") -> User:
        user = User.create(
            first_name=nombre,
            last_name="Prueba",
            email_str=f"{nombre.lower()}@test.com",
            plain_password="Secure!Pw2026x",
        )
        if como == "anonimizada":
            user.anonimiza(ahora_utc_sin_zona())
        elif como == "desactivada":
            user.deactivate()
        async with self.users:
            await self.users.users.save(user)
        return user

    def apunta_el_orden(self) -> None:
        """Apunta, en orden, los bloqueos de cuentas y las lecturas de la amistad."""
        repo_users, repo_amistades = self.users.users, self.social.friendships
        for repo, metodo, nombre in (
            (repo_users, "lock_active", "cuenta"),
            (repo_amistades, "find_by_pair", "amistad"),
            (repo_amistades, "find_by_pair_for_update", "amistad"),
        ):
            original = getattr(repo, metodo)

            async def espia(*args, _original=original, _nombre=nombre, **kwargs):
                self.orden.append(_nombre)
                return await _original(*args, **kwargs)

            setattr(repo, metodo, AsyncMock(side_effect=espia))

    async def pide(self, de: User, a: User):
        return await SendFriendRequestUseCase(self.social, self.users).execute(
            SendFriendRequestRequestDTO(requester_id=de.id.value, addressee_id=a.id.value)
        )

    async def bloquea(self, quien: User, a: User):
        return await BlockUserUseCase(self.social, self.users).execute(
            str(quien.id.value), str(a.id.value)
        )


@pytest.mark.parametrize("como", ["desactivada", "anonimizada"])
async def test_pedir_amistad_a_una_cuenta_inactiva_da_no_encontrada(como):
    """
    Given: Una cuenta desactivada o borrada (anonimizada)
    When: Otra le pide amistad
    Then: AddresseeNotFoundError, y ninguna amistad
    """
    e = _Escenario()
    ana, luis = await e.cuenta("Ana"), await e.cuenta("Luis", como)

    with pytest.raises(AddresseeNotFoundError):
        await e.pide(ana, luis)

    async with e.social:
        assert await e.social.friendships.find_by_pair(ana.id, luis.id) is None


async def test_pedir_amistad_con_la_cuenta_propia_inactiva_da_401():
    """
    Given: La cuenta de quien pide, desactivada a mitad de la petición
    When: Pide amistad a una activa
    Then: AccountNoLongerActiveError, y ninguna amistad
    """
    e = _Escenario()
    ana, luis = await e.cuenta("Ana", "desactivada"), await e.cuenta("Luis")

    with pytest.raises(AccountNoLongerActiveError):
        await e.pide(ana, luis)

    async with e.social:
        assert await e.social.friendships.find_by_pair(ana.id, luis.id) is None


async def test_pedir_amistad_bloquea_las_cuentas_antes_que_la_amistad():
    """
    Given: Dos cuentas activas
    When: Una pide amistad a la otra
    Then: Las dos cuentas se bloquean antes de leer la amistad, y la solicitud se crea
    """
    e = _Escenario()
    ana, luis = await e.cuenta("Ana"), await e.cuenta("Luis")
    e.apunta_el_orden()

    respuesta = await e.pide(ana, luis)

    assert respuesta.status == "PENDING"
    assert e.orden[:3] == ["cuenta", "cuenta", "amistad"]


@pytest.mark.parametrize("como", ["desactivada", "anonimizada"])
async def test_bloquear_a_una_cuenta_inactiva_da_no_encontrada(como):
    """
    Given: Una cuenta desactivada o borrada (anonimizada)
    When: Otra la bloquea
    Then: AddresseeNotFoundError, y ningún bloqueo
    """
    e = _Escenario()
    ana, luis = await e.cuenta("Ana"), await e.cuenta("Luis", como)

    with pytest.raises(AddresseeNotFoundError):
        await e.bloquea(ana, luis)

    async with e.social:
        assert await e.social.friendships.find_by_pair(ana.id, luis.id) is None


async def test_bloquear_con_la_cuenta_propia_inactiva_da_401():
    """Given: quien bloquea, desactivada a mitad / When: bloquea / Then: 401 y nada."""
    e = _Escenario()
    ana, luis = await e.cuenta("Ana", "desactivada"), await e.cuenta("Luis")

    with pytest.raises(AccountNoLongerActiveError):
        await e.bloquea(ana, luis)

    async with e.social:
        assert await e.social.friendships.find_by_pair(ana.id, luis.id) is None


async def test_bloquear_bloquea_las_cuentas_antes_que_la_amistad():
    """
    Given: Dos cuentas activas
    When: Una bloquea a la otra
    Then: Las dos cuentas se bloquean antes de la fila de la amistad, y queda bloqueada
    """
    e = _Escenario()
    ana, luis = await e.cuenta("Ana"), await e.cuenta("Luis")
    e.apunta_el_orden()

    respuesta = await e.bloquea(ana, luis)

    assert respuesta.status == "BLOCKED"
    assert e.orden[:3] == ["cuenta", "cuenta", "amistad"]
