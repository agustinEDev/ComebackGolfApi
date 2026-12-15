"""
El repositorio de enlaces sobre PostgreSQL con enlaces personales (ADR-067): los de grupo y
los personales de un mismo destino no se mezclan.

| Caso | Situación                                            | Resultado                            |
|------|------------------------------------------------------|--------------------------------------|
| R1   | Un destino con su enlace de grupo y uno personal     | El vivo de grupo es el de grupo; el  |
|      | creado después                                       | último de grupo, también; el         |
|      |                                                      | personal, por su hueco               |
| R2   | Solo uno personal                                    | Ninguno de grupo, vivo ni último     |
| R3   | El personal de un hueco, buscado en otro destino     | Ninguno: el hueco y su destino       |
| R4   | Uno de grupo de una partida creado por la versión    | Nunca sale como el vivo de grupo     |
|      | anterior tras migrar (durante el despliegue)         | (ni en memoria)                      |
"""

import uuid

import pytest

from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.invite_link.infrastructure.persistence.sqlalchemy.invite_link_repository import (
    SQLAlchemyInviteLinkRepository,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.conftest import create_authenticated_user
from tests.integration.modules.invite_link.test_carreras_de_los_enlaces import _sesion

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

COMP = InviteTargetKind.COMPETITION


async def _creador(client) -> UserId:
    cuenta = await create_authenticated_user(
        client, f"rep_{uuid.uuid4().hex[:6]}@test.com", "P@ssw0rd123!", "Ana", "Repo"
    )
    return UserId(cuenta["user"]["id"])


async def test_group_and_personal_links_of_a_target_do_not_mix(client):
    """R1"""
    ana, destino, hueco = await _creador(client), uuid.uuid4(), uuid.uuid4()
    de_grupo = InviteLink.create(COMP, destino, ana, ahora_utc_sin_zona())
    async with _sesion() as sesion:
        repo = SQLAlchemyInviteLinkRepository(sesion)
        await repo.add_unless_one_is_live(de_grupo)
        personal = await repo.add_unless_one_is_live(
            InviteLink.create(COMP, destino, ana, ahora_utc_sin_zona(), personal_for=hueco)
        )
        await sesion.commit()

        assert personal.id != de_grupo.id and personal.personal_for == hueco
        assert (await repo.find_live_for_target(COMP, destino)).id == de_grupo.id
        assert (await repo.last_for_target(COMP, destino)).id == de_grupo.id
        assert (await repo.find_live_for_target(COMP, destino, hueco)).id == personal.id


async def test_only_a_personal_link_is_no_group_link(client):
    """R2"""
    ana, destino = await _creador(client), uuid.uuid4()
    async with _sesion() as sesion:
        repo = SQLAlchemyInviteLinkRepository(sesion)
        await repo.add_unless_one_is_live(
            InviteLink.create(COMP, destino, ana, ahora_utc_sin_zona(), personal_for=uuid.uuid4())
        )
        await sesion.commit()

        assert await repo.find_live_for_target(COMP, destino) is None
        assert await repo.last_for_target(COMP, destino) is None


async def test_a_personal_link_is_found_only_with_its_own_target(client):
    """R3"""
    ana, destino, otro, hueco = await _creador(client), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with _sesion() as sesion:
        repo = SQLAlchemyInviteLinkRepository(sesion)
        await repo.add_unless_one_is_live(
            InviteLink.create(COMP, destino, ana, ahora_utc_sin_zona(), personal_for=hueco)
        )
        await sesion.commit()

        assert await repo.find_live_for_target(COMP, otro, hueco) is None
        assert (await repo.find_live_for_target(COMP, destino, hueco)).target_id == destino


async def test_an_old_version_group_link_of_a_quick_match_is_never_live(client):
    """R4"""
    from src.modules.invite_link.infrastructure.persistence.in_memory.in_memory_invite_link_repository import (
        InMemoryInviteLinkRepository,
    )
    from tests.conftest import sql_en_la_bd_de_test

    ana, partida = await _creador(client), uuid.uuid4()
    await sql_en_la_bd_de_test(
        "insert into invite_links (id, target_kind, target_id, created_by, created_at) "
        "values (:id, 'QUICK_MATCH', :m, :u, timezone('utc', now()))",
        id=str(uuid.uuid4()),
        m=str(partida),
        u=str(ana.value),
    )
    memoria = InMemoryInviteLinkRepository()
    await memoria.add_unless_one_is_live(
        InviteLink.create(InviteTargetKind.QUICK_MATCH, partida, ana, ahora_utc_sin_zona())
    )

    async with _sesion() as sesion:
        repo = SQLAlchemyInviteLinkRepository(sesion)
        assert await repo.find_live_for_target(InviteTargetKind.QUICK_MATCH, partida) is None
    assert await memoria.find_live_for_target(InviteTargetKind.QUICK_MATCH, partida) is None
