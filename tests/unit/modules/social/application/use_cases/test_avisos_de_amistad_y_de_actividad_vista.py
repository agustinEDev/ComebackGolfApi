"""
Los avisos al móvil de las amistades y de Actividad vista (ADR-063, tabla del 4 dic).

    #   lo que pasa                         | aviso (en la misma transacción)
    ----|---------------------------------|-------------------------------------------
    F1  Luis manda una solicitud a Ana    | ALERT FRIEND_REQUEST para Ana, actor Luis
    F2  la solicitud falla (a sí mismo)   | nada
    F3  Ana la acepta                     | BADGE para Ana y para Luis
    F4  Luis la cancela                   | BADGE para Ana, actor Luis
    F5  Ana marca Actividad como vista    | BADGE para Ana
"""

import pytest

from src.modules.social.application.dto.friendship_dto import (
    RespondFriendRequestRequestDTO,
    SendFriendRequestRequestDTO,
)
from src.modules.social.application.use_cases.mark_feed_as_seen_use_case import (
    MarkFeedAsSeenUseCase,
)
from src.modules.social.application.use_cases.remove_friend_use_case import RemoveFriendUseCase
from src.modules.social.application.use_cases.respond_friend_request_use_case import (
    RespondFriendRequestUseCase,
)
from src.modules.social.application.use_cases.send_friend_request_use_case import (
    SendFriendRequestUseCase,
)
from src.modules.social.domain.exceptions.social_violations import SelfFriendRequestViolation
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.aviso_push import PushKind, PushReason
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)

pytestmark = pytest.mark.asyncio


class BuzonQueApunta:
    def __init__(self):
        self.avisos = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)

    async def traslada_origenes(self, de_a):
        self.traslados = dict(de_a)


async def _usuario(user_uow, nombre):
    user = User.create(
        first_name=nombre,
        last_name="Pérez",
        email_str=f"{nombre.lower()}@example.com",
        plain_password="SecureP@ssw0rd123",
    )
    async with user_uow:
        await user_uow.users.save(user)
    return user


@pytest.fixture
async def escena():
    social, usuarios, buzon = InMemorySocialUnitOfWork(), InMemoryUnitOfWork(), BuzonQueApunta()
    ana, luis = await _usuario(usuarios, "Ana"), await _usuario(usuarios, "Luis")
    return social, usuarios, buzon, ana, luis


async def _solicitud(social, usuarios, buzon, de, a):
    return await SendFriendRequestUseCase(social, usuarios, buzon=buzon).execute(
        SendFriendRequestRequestDTO(requester_id=de.id.value, addressee_id=a.id.value)
    )


class TestAvisosDeAmistad:
    async def test_send_friend_request_queues_an_alert_for_the_addressee(self, escena):
        """
        Given: Luis y Ana sin relación (F1)
        When: Luis le manda una solicitud
        Then: Una ALERT de solicitud para Ana, con Luis de actor
        """
        social, usuarios, buzon, ana, luis = escena

        await _solicitud(social, usuarios, buzon, luis, ana)

        assert [(a.user_id, a.kind, a.reason, a.actor_id) for a in buzon.avisos] == [
            (ana.id, PushKind.ALERT, PushReason.FRIEND_REQUEST, luis.id)
        ]

    async def test_send_friend_request_to_oneself_queues_nothing(self, escena):
        """
        Given: Ana (F2)
        When: Se manda una solicitud a sí misma
        Then: Falla y no se encola nada
        """
        social, usuarios, buzon, ana, _ = escena

        with pytest.raises(SelfFriendRequestViolation):
            await _solicitud(social, usuarios, buzon, ana, ana)

        assert buzon.avisos == []

    async def test_respond_friend_request_badges_both(self, escena):
        """
        Given: Una solicitud de Luis a Ana (F3)
        When: Ana la acepta
        Then: Un BADGE para Ana y otro para Luis
        """
        social, usuarios, buzon, ana, luis = escena
        solicitud = await _solicitud(social, usuarios, BuzonQueApunta(), luis, ana)

        await RespondFriendRequestUseCase(social, usuarios, buzon=buzon).execute(
            RespondFriendRequestRequestDTO(
                friendship_id=solicitud.id, user_id=ana.id.value, action="ACCEPT"
            )
        )

        assert {(a.user_id, a.kind) for a in buzon.avisos} == {
            (ana.id, PushKind.BADGE),
            (luis.id, PushKind.BADGE),
        }

    async def test_remove_pending_request_badges_the_other(self, escena):
        """
        Given: Una solicitud de Luis a Ana (F4)
        When: Luis la cancela
        Then: Un BADGE para Ana (una solicitud menos) y otro para Luis, sin actor
        """
        social, usuarios, buzon, ana, luis = escena
        solicitud = await _solicitud(social, usuarios, BuzonQueApunta(), luis, ana)

        await RemoveFriendUseCase(social, buzon=buzon).execute(
            str(solicitud.id), str(luis.id.value)
        )

        assert [(a.user_id, a.kind, a.actor_id) for a in buzon.avisos] == [
            (ana.id, PushKind.BADGE, None),
            (luis.id, PushKind.BADGE, None),
        ]

    async def test_mark_feed_as_seen_badges_the_user(self, escena):
        """
        Given: Ana (F5)
        When: Marca Actividad como vista
        Then: Un BADGE para ella
        """
        _, usuarios, buzon, ana, _ = escena

        await MarkFeedAsSeenUseCase(usuarios, buzon=buzon).execute(str(ana.id.value))

        assert [(a.user_id, a.kind) for a in buzon.avisos] == [(ana.id, PushKind.BADGE)]


class TestOrigenYCompartir:
    async def test_friend_request_alert_names_its_request(self, escena):
        """
        Given: Luis y Ana
        When: Luis manda la solicitud
        Then: La ALERT lleva la solicitud como origen (contestada o cancelada, no suena)
        """
        from src.modules.user.domain.value_objects.aviso_push import PushSource

        social, usuarios, buzon, ana, luis = escena

        solicitud = await _solicitud(social, usuarios, buzon, luis, ana)

        (aviso,) = buzon.avisos
        assert (aviso.source_kind, aviso.source_id) == (
            PushSource.FRIEND_REQUEST,
            str(solicitud.id),
        )

    async def test_turning_sharing_off_badges_every_friend(self, escena):
        """
        Given: Ana, amiga de Luis, con un logro que él ve
        When: Ana apaga la publicación
        Then: Un BADGE para Luis: deja de verlo y su número cambia
        """
        from datetime import datetime

        from src.modules.social.application.use_cases.set_activity_sharing_use_case import (
            SetActivitySharingUseCase,
        )
        from src.modules.social.domain.entities.activity_event import ActivityEvent
        from src.modules.social.domain.value_objects.activity_event_type import (
            ActivityEventType,
        )

        social, usuarios, buzon, ana, luis = escena
        solicitud = await _solicitud(social, usuarios, BuzonQueApunta(), luis, ana)
        await RespondFriendRequestUseCase(social, usuarios).execute(
            RespondFriendRequestRequestDTO(
                friendship_id=solicitud.id, user_id=ana.id.value, action="ACCEPT"
            )
        )
        await social.activity_events.add_many(
            [
                ActivityEvent.create(
                    user_id=ana.id,
                    type=ActivityEventType.BIRDIE,
                    occurred_at=datetime(2026, 12, 4),
                    source_match_id="m-1",
                )
            ]
        )

        await SetActivitySharingUseCase(usuarios, social, buzon).execute(str(ana.id.value), False)

        assert [(a.user_id, a.kind) for a in buzon.avisos] == [(luis.id, PushKind.BADGE)]


class TestAvisosDelBloqueo:
    async def test_block_and_unblock_badge_both_without_actor(self, escena):
        """
        Given: Ana y Luis
        When: Ana bloquea a Luis y luego le desbloquea
        Then: Cada vez, un BADGE para los dos y sin actor (con actor, el bloqueo lo
              filtraría)
        """
        from src.modules.social.application.use_cases.block_user_use_case import (
            BlockUserUseCase,
        )

        social, usuarios, buzon, ana, luis = escena

        bloqueo = await BlockUserUseCase(social, usuarios, buzon).execute(
            str(ana.id.value), str(luis.id.value)
        )
        assert {(a.user_id, a.kind, a.actor_id) for a in buzon.avisos} == {
            (ana.id, PushKind.BADGE, None),
            (luis.id, PushKind.BADGE, None),
        }
        buzon.avisos.clear()

        await RemoveFriendUseCase(social, buzon=buzon).execute(str(bloqueo.id), str(ana.id.value))

        assert {(a.user_id, a.kind, a.actor_id) for a in buzon.avisos} == {
            (ana.id, PushKind.BADGE, None),
            (luis.id, PushKind.BADGE, None),
        }
