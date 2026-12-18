"""
Si quien mira llega al perfil de quien compartió unas estadísticas: la regla del perfil
(`me_bloqueo`, ADR-069).

| Caso | Situación                                               | Resultado |
|------|---------------------------------------------------------|-----------|
| R7   | Activa, sin bloqueo (o amigos)                          | Sí        |
| R8   | No comparte su actividad (su perfil se ve igual)        | Sí        |
| R9   | El dueño bloqueó a quien mira                           | No        |
| R9   | Quien mira bloqueó al dueño / se bloquearon los dos     | Sí / Sí   |
| R10  | Cuenta desactivada / que no existe                      | No / No   |
| R11  | Un bloqueo del dueño con un tercero                     | Sí        |
"""

import pytest

from src.modules.share.infrastructure.adapters.perfiles_adapter import PerfilesALaVistaAdapter
from src.modules.social.domain.entities.friendship import Friendship
from src.modules.social.domain.value_objects.friendship_id import FriendshipId
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)

pytestmark = pytest.mark.asyncio


class _Escena:
    def __init__(self):
        self.usuarios = InMemoryUnitOfWork()
        self.social = InMemorySocialUnitOfWork()
        self.adaptador = PerfilesALaVistaAdapter(self.usuarios, self.social)

    async def cuenta(self, nombre: str, comparte: bool = True, activa: bool = True) -> UserId:
        user = User.create(
            first_name=nombre,
            last_name="Prueba",
            email_str=f"{nombre.lower()}@test.com",
            plain_password="CurrentPassword123!",
        )
        user.set_activity_sharing(comparte)
        if not activa:
            user.deactivate()
        async with self.usuarios:
            await self.usuarios.users.save(user)
        return user.id

    async def bloquea(self, quien: UserId, a_quien: UserId) -> None:
        async with self.social:
            await self.social.friendships.add(
                Friendship.create_blocked(FriendshipId.generate(), quien, a_quien)
            )

    async def amigos(self, uno: UserId, otro: UserId) -> None:
        amistad = Friendship.create(FriendshipId.generate(), uno, otro)
        amistad.accept()
        async with self.social:
            await self.social.friendships.add(amistad)

    async def se_ve(self, quien_mira: UserId, cuenta: UserId) -> bool:
        return await self.adaptador.se_ve(quien_mira.value, cuenta.value)


async def test_r7_active_account_sharing_its_activity_is_seen_also_by_a_friend():
    escena = _Escena()
    ana, bea, luis = (
        await escena.cuenta("Ana"),
        await escena.cuenta("Bea"),
        await escena.cuenta("Luis"),
    )
    await escena.amigos(ana, luis)

    assert await escena.se_ve(bea, ana) is True
    assert await escena.se_ve(luis, ana) is True


async def test_r8_account_not_sharing_its_activity_is_still_seen():
    escena = _Escena()
    ana, bea = await escena.cuenta("Ana", comparte=False), await escena.cuenta("Bea")

    assert await escena.se_ve(bea, ana) is True


async def test_r9_the_sharer_blocked_the_viewer_hides_the_profile():
    escena = _Escena()
    ana, bea = await escena.cuenta("Ana"), await escena.cuenta("Bea")
    await escena.bloquea(ana, bea)

    assert await escena.se_ve(bea, ana) is False


async def test_r9_the_viewer_blocked_the_sharer_still_sees_the_profile():
    escena = _Escena()
    ana, bea = await escena.cuenta("Ana"), await escena.cuenta("Bea")
    await escena.bloquea(bea, ana)

    assert await escena.se_ve(bea, ana) is True


async def test_r9_both_blocked_each_other_still_sees_the_profile():
    escena = _Escena()
    ana, bea = await escena.cuenta("Ana"), await escena.cuenta("Bea")
    amistad = Friendship.create_blocked(FriendshipId.generate(), ana, bea)
    amistad.block(bea)
    async with escena.social:
        await escena.social.friendships.add(amistad)

    assert await escena.se_ve(bea, ana) is True


async def test_r10_deactivated_or_unknown_account_is_not_seen():
    escena = _Escena()
    ana, bea = await escena.cuenta("Ana", activa=False), await escena.cuenta("Bea")

    assert await escena.se_ve(bea, ana) is False
    assert await escena.se_ve(bea, UserId.generate()) is False


async def test_r11_a_block_with_someone_else_does_not_hide_it():
    escena = _Escena()
    ana, bea, rita = (
        await escena.cuenta("Ana"),
        await escena.cuenta("Bea"),
        await escena.cuenta("Rita"),
    )
    await escena.bloquea(ana, rita)
    await escena.bloquea(rita, bea)

    assert await escena.se_ve(bea, ana) is True
