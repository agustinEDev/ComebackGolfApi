"""
Lo que Actividad publica, avisado al móvil (ADR-063, tabla del dueño del 4 dic 2026).

    #   evento publicado                                    | aviso
    ----|-------------------------------------------------|-------------------------------
    A1  un aviso SELF de la tabla (invitación, salida...)  | ALERT a su destinatario, con
                                                            |   los datos de su texto
    A2  «se ha apuntado» (al organizador)                  | ALERT con el jugador de actor
    A3  un logro propio (BOTH)                             | BADGE al autor (sin sonido) y
                                                            |   BADGE a cada amigo, con el
                                                            |   autor de actor
    A4  un logro publicado oculto                          | solo el BADGE del autor
    A5  «X se ha apuntado» (FRIENDS)                        | solo BADGE a sus amigos
    A6  el mismo evento otra vez (la clave única lo salta)  | nada
    A7  resultado de partido / partida rápida              | ALERT con su partida de ruta
    A8  nunca un dato fuera de la lista (hándicap, nombre) | el payload no se cuela
"""

import contextlib
from datetime import datetime
from uuid import uuid4

import pytest

from src.modules.social.application.avisos_de_actividad import (
    SUENAN,
    avisos_de_los_eventos,
    publica_y_avisa,
)
from src.modules.social.domain.entities.activity_event import ActivityEvent
from src.modules.social.domain.entities.friendship import Friendship
from src.modules.social.domain.value_objects.activity_audience import AUDIENCE_BY_TYPE
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.social.domain.value_objects.friendship_id import FriendshipId
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from src.modules.user.domain.value_objects.aviso_push import AvisoPush, PushKind, PushReason
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio

ANA, LUIS, EVA = UserId.generate(), UserId.generate(), UserId.generate()
TORNEO = {
    "competition_id": "c-1",
    "competition_name": "Copa",
    "start_date": "2026-12-05",
    "end_date": "2026-12-06",
}


class BuzonQueApunta:
    def __init__(self):
        self.avisos: list[AvisoPush] = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)

    async def traslada_origenes(self, de_a):
        self.traslados = dict(de_a)


def _evento(user_id, tipo, payload=None, origen="m-1", visible=True) -> ActivityEvent:
    return ActivityEvent.create(
        user_id=user_id,
        type=tipo,
        occurred_at=datetime(2026, 12, 4),
        source_match_id=origen,
        payload=payload,
        visible_to_friends=visible,
    )


async def _amigos(uow, a: UserId, b: UserId) -> None:
    amistad = Friendship.create(id=FriendshipId(uuid4()), requester_id=a, addressee_id=b)
    amistad.accept()
    await uow.friendships.add(amistad)


class TestAvisosDeActividad:
    def test_every_alert_type_is_seen_by_its_recipient_and_has_a_reason(self):
        """
        Given: Los tipos que suenan
        When: Se miran su público y su motivo
        Then: Todos los ve su destinatario y tienen motivo con su nombre
        """
        for tipo in SUENAN:
            assert AUDIENCE_BY_TYPE[tipo].seen_by_author
            assert PushReason(tipo.value)

    async def test_self_notice_queues_an_alert_with_its_text_data(self):
        """
        Given: Una salida asignada a Ana (A1)
        When: Se calculan sus avisos
        Then: Una ALERT para Ana con el torneo, el día y la hora, y nada más
        """
        uow = InMemorySocialUnitOfWork()
        evento = _evento(
            ANA,
            ActivityEventType.TEE_TIME_ASSIGNED,
            {**TORNEO, "round_date": "2026-12-05", "tee_time": "09:10", "partner_ids": ["x"]},
            visible=False,
        )

        (aviso,) = await avisos_de_los_eventos(uow, [evento])

        assert (aviso.user_id, aviso.kind, aviso.reason) == (
            ANA,
            PushKind.ALERT,
            PushReason.TEE_TIME_ASSIGNED,
        )
        assert dict(aviso.params) == {
            "competition_id": "c-1",
            "competition_name": "Copa",
            "round_date": "2026-12-05",
            "tee_time": "09:10",
        }

    async def test_player_joined_has_the_player_as_actor(self):
        """
        Given: «Luis se ha apuntado» para el organizador Ana (A2)
        When: Se calculan sus avisos
        Then: Una ALERT para Ana con Luis de actor (los bloqueos se miran con él)
        """
        uow = InMemorySocialUnitOfWork()
        evento = _evento(
            ANA,
            ActivityEventType.PLAYER_JOINED,
            {**TORNEO, "player_id": str(LUIS.value), "player_name": "Luis"},
        )

        (aviso,) = await avisos_de_los_eventos(uow, [evento])

        assert aviso.actor_id == LUIS
        assert aviso.group_key == "PLAYER_JOINED:c-1"
        assert "player_name" not in aviso.params

    async def test_own_achievement_badges_author_and_friends_silently(self):
        """
        Given: Un birdie visible de Ana, amiga de Luis y de Eva (A3)
        When: Se calculan sus avisos
        Then: Un BADGE para Ana y uno para cada amiga, sin actor (solo su número); ninguna
              ALERT
        """
        uow = InMemorySocialUnitOfWork()
        await _amigos(uow, ANA, LUIS)
        await _amigos(uow, EVA, ANA)

        avisos = await avisos_de_los_eventos(uow, [_evento(ANA, ActivityEventType.BIRDIE)])

        assert all(a.kind is PushKind.BADGE for a in avisos)
        assert {(a.user_id, a.actor_id) for a in avisos} == {
            (ANA, None),
            (LUIS, None),
            (EVA, None),
        }

    async def test_hidden_achievement_badges_only_its_author(self):
        """
        Given: Un birdie de Ana publicado oculto (A4)
        When: Se calculan sus avisos
        Then: Solo el BADGE de Ana
        """
        uow = InMemorySocialUnitOfWork()
        await _amigos(uow, ANA, LUIS)

        avisos = await avisos_de_los_eventos(
            uow, [_evento(ANA, ActivityEventType.BIRDIE, visible=False)]
        )

        assert [(a.user_id, a.kind) for a in avisos] == [(ANA, PushKind.BADGE)]

    async def test_friends_only_event_badges_only_the_friends(self):
        """
        Given: «Ana se ha apuntado a Copa», que solo ven sus amigos (A5)
        When: Se calculan sus avisos
        Then: Un BADGE para Luis y nada para Ana
        """
        uow = InMemorySocialUnitOfWork()
        await _amigos(uow, ANA, LUIS)

        avisos = await avisos_de_los_eventos(
            uow, [_evento(ANA, ActivityEventType.ENROLLED_IN_TOURNAMENT, TORNEO)]
        )

        assert [(a.user_id, a.kind, a.actor_id) for a in avisos] == [(LUIS, PushKind.BADGE, None)]

    async def test_publica_y_avisa_same_event_again_queues_nothing(self):
        """
        Given: Un aviso ya publicado (A6)
        When: Se publica otra vez (un reintento)
        Then: La segunda vez no entra ni encola nada
        """
        uow = InMemorySocialUnitOfWork()
        buzon = BuzonQueApunta()
        evento = _evento(ANA, ActivityEventType.ENROLLMENT_APPROVED, TORNEO, origen="c-1")
        otra_vez = _evento(ANA, ActivityEventType.ENROLLMENT_APPROVED, TORNEO, origen="c-1")

        primeros = await publica_y_avisa(uow, buzon, [evento])
        segundos = await publica_y_avisa(uow, buzon, [otra_vez])

        assert primeros == [evento]
        assert segundos == []
        assert [a.reason for a in buzon.avisos] == [PushReason.ENROLLMENT_APPROVED]

    @pytest.mark.parametrize(
        ("tipo", "clave"),
        [
            (ActivityEventType.TOURNAMENT_MATCH_RESULT, "match_id"),
            (ActivityEventType.QUICK_MATCH_FINISHED, "quick_match_id"),
        ],
    )
    async def test_results_carry_their_match_for_the_route(self, tipo, clave):
        """
        Given: El resultado de un partido o de una partida rápida (A7)
        When: Se calculan sus avisos
        Then: La ALERT lleva su partida (la de la tarjeta)
        """
        uow = InMemorySocialUnitOfWork()

        avisos = await avisos_de_los_eventos(uow, [_evento(ANA, tipo, {"position": 1}, "m-9")])

        alerta = next(a for a in avisos if a.user_id == ANA)
        assert alerta.params[clave] == "m-9"

    async def test_payload_with_personal_data_never_reaches_the_params(self):
        """
        Given: Un payload con hándicap, nombre y correo (A8)
        When: Se calculan sus avisos
        Then: Ninguno pasa a los datos del aviso
        """
        uow = InMemorySocialUnitOfWork()
        evento = _evento(
            ANA,
            ActivityEventType.ENROLLMENT_CONFIRMED,
            {**TORNEO, "handicap": 12.4, "player_name": "Ana", "email": "a@b.c"},
        )

        (aviso,) = await avisos_de_los_eventos(uow, [evento])

        assert set(aviso.params) == {"competition_id", "competition_name"}


class TestLosAvisosDeCompeticionEncolan:
    async def test_invited_then_answered_queues_alert_and_then_badge(self):
        """
        Given: Los avisos de competición con un buzón
        When: Invitan a Ana y luego ella contesta
        Then: Primero una ALERT de invitación (a la ruta de invitaciones) y, al contestar,
              su aviso se retira y se encola su número (baja)
        """
        from datetime import date

        from src.modules.social.application.use_cases.publish_competition_notices_use_case import (
            PublishCompetitionNoticesUseCase,
            TournamentRef,
        )
        from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
            InMemoryUnitOfWork,
        )

        buzon = BuzonQueApunta()
        avisos = PublishCompetitionNoticesUseCase(
            InMemorySocialUnitOfWork(), InMemoryUnitOfWork(), buzon
        )
        torneo = TournamentRef("c-1", "Copa", date(2026, 12, 5), date(2026, 12, 6), True)

        await avisos.invited(ANA, torneo, "inv-1")
        await avisos.invitation_answered(ANA, "inv-1")

        assert [(a.user_id, a.kind, a.reason) for a in buzon.avisos] == [
            (ANA, PushKind.ALERT, PushReason.INVITED_TO_TOURNAMENT),
            (ANA, PushKind.BADGE, None),
        ]
        assert buzon.avisos[0].params["competition_name"] == "Copa"


class TestActorMalFormado:
    @pytest.mark.parametrize("player_id", ["no-es-un-uuid", 12345, "   "])
    async def test_malformed_player_id_publishes_without_actor(self, player_id):
        """
        Given: «Se ha apuntado» con un player_id mal formado en el payload
        When: Se publica y se calculan sus avisos
        Then: Entra igual, y su ALERT va sin actor (nunca deshace la publicación)
        """
        uow = InMemorySocialUnitOfWork()
        buzon = BuzonQueApunta()
        evento = _evento(
            ANA, ActivityEventType.PLAYER_JOINED, {**TORNEO, "player_id": player_id}, "c-9"
        )

        nuevos = await publica_y_avisa(uow, buzon, [evento])

        assert nuevos == [evento]
        assert [(a.reason, a.actor_id) for a in buzon.avisos] == [(PushReason.PLAYER_JOINED, None)]


class TestRepublicarLoMismo:
    async def _avisos(self):
        from datetime import date

        from src.modules.social.application.use_cases.publish_competition_notices_use_case import (
            PublishCompetitionNoticesUseCase,
            StandingRef,
            TournamentRef,
        )
        from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
            InMemoryUnitOfWork,
        )

        buzon = BuzonQueApunta()
        avisos = PublishCompetitionNoticesUseCase(
            InMemorySocialUnitOfWork(), InMemoryUnitOfWork(), buzon
        )
        torneo = TournamentRef("c-1", "Copa", date(2026, 12, 5), date(2026, 12, 6), True)
        return avisos, buzon, torneo, StandingRef

    async def test_handicaps_not_updated_again_with_another_count_only_badges(self):
        """
        Given: «3 jugadores sin actualizar con la RFEG» ya avisado al organizador
        When: Otra pasada lo vuelve a publicar con 2, y otra igual
        Then: La primera vez suena; las otras, solo el número (es el mismo aviso)
        """
        avisos, buzon, torneo, _ = await self._avisos()

        await avisos.handicaps_not_updated(ANA, torneo, 3)
        await avisos.handicaps_not_updated(ANA, torneo, 2)
        await avisos.handicaps_not_updated(ANA, torneo, 2)

        assert [a.kind for a in buzon.avisos] == [
            PushKind.ALERT,
            PushKind.BADGE,
            PushKind.BADGE,
        ]

    async def test_every_alert_names_its_activity_event(self):
        """
        Given: Una invitación publicada
        When: Se calcula su aviso
        Then: Lleva el evento como origen (si se retira antes de salir, no suena)
        """
        from src.modules.user.domain.value_objects.aviso_push import PushSource

        uow = InMemorySocialUnitOfWork()
        evento = _evento(ANA, ActivityEventType.INVITED_TO_TOURNAMENT, TORNEO, "inv-1")

        (aviso,) = await avisos_de_los_eventos(uow, [evento])

        assert (aviso.source_kind, aviso.source_id) == (PushSource.ACTIVITY_EVENT, str(evento.id))


class TestLaNoticiaQueVuelve:
    async def test_a_pending_alert_follows_its_notice_when_republished_unchanged(self):
        """
        Given: «3 jugadores sin actualizar» encolado (aún sin salir) para el organizador
        When: Otra pasada lo vuelve a publicar igual (se borra y entra uno nuevo)
        Then: La alerta pendiente apunta al evento nuevo: su causa sigue ahí y saldrá
        """
        from datetime import date

        from src.modules.social.application.use_cases.publish_competition_notices_use_case import (
            PublishCompetitionNoticesUseCase,
            TournamentRef,
        )
        from src.modules.user.infrastructure.persistence.in_memory.in_memory_push_outbox_repository import (
            InMemoryPushOutboxRepository,
        )
        from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
            InMemoryUnitOfWork,
        )

        social = InMemorySocialUnitOfWork()
        cola = InMemoryPushOutboxRepository(con_tokens={ANA})
        avisos = PublishCompetitionNoticesUseCase(social, InMemoryUnitOfWork(), cola)
        torneo = TournamentRef("c-1", "Copa", date(2026, 12, 5), date(2026, 12, 6), True)

        await avisos.handicaps_not_updated(ANA, torneo, 3)
        await avisos.handicaps_not_updated(ANA, torneo, 3)

        (nuevo,) = await social.activity_events.find_from_source(
            "c-1", [ActivityEventType.HANDICAPS_NOT_UPDATED]
        )
        alertas = [f for f in cola.filas.values() if f.es_alerta]
        assert [a.source_id for a in alertas] == [str(nuevo.id)]


class TestQuienTerminaYLoRetirado:
    async def test_finisher_gets_only_the_badge_and_the_others_the_alert(self):
        """
        Given: El «cómo acabó» de Ana (que pulsó «Terminar») y el de Luis
        When: Se calculan sus avisos con Ana silenciada (ADR-063, 4 dic 2026)
        Then: Ana, solo BADGE; Luis, la ALERT
        """
        uow = InMemorySocialUnitOfWork()
        eventos = [
            _evento(ANA, ActivityEventType.QUICK_MATCH_FINISHED, {"position": 1}, "q-1"),
            _evento(LUIS, ActivityEventType.QUICK_MATCH_FINISHED, {"position": 2}, "q-1"),
        ]

        avisos = await avisos_de_los_eventos(uow, eventos, silenciados=(ANA,))

        assert {(a.user_id, a.kind) for a in avisos} == {
            (ANA, PushKind.BADGE),
            (LUIS, PushKind.ALERT),
        }

    async def test_closing_without_a_finisher_alerts_everyone(self):
        """
        Given: La partida que se cierra sola (nadie pulsó «Terminar»)
        When: Se publica sin silenciados
        Then: Los dos reciben la ALERT
        """
        uow = InMemorySocialUnitOfWork()
        buzon = BuzonQueApunta()
        eventos = [
            _evento(ANA, ActivityEventType.QUICK_MATCH_FINISHED, {"position": 1}, "q-2"),
            _evento(LUIS, ActivityEventType.QUICK_MATCH_FINISHED, {"position": 2}, "q-2"),
        ]

        await publica_y_avisa(uow, buzon, eventos)

        assert {(a.user_id, a.kind) for a in buzon.avisos} == {
            (ANA, PushKind.ALERT),
            (LUIS, PushKind.ALERT),
        }

    async def test_withdrawn_events_badge_who_saw_them(self):
        """
        Given: Un aviso SELF de Ana y un «se ha apuntado» (FRIENDS) visible de Luis, amigo
               de Eva, retirados al cancelarse el torneo
        When: Se avisa de lo retirado
        Then: Un BADGE para Ana (su aviso) y otro para Eva (lo veía de Luis), y la lista
              queda vacía
        """
        from src.modules.social.application.avisos_de_actividad import avisa_lo_retirado

        uow = InMemorySocialUnitOfWork()
        await _amigos(uow, LUIS, EVA)
        await uow.activity_events.add_many(
            [
                _evento(ANA, ActivityEventType.ENROLLMENT_CONFIRMED, TORNEO, "c-1"),
                _evento(LUIS, ActivityEventType.ENROLLED_IN_TOURNAMENT, TORNEO, "c-1"),
            ]
        )
        await uow.activity_events.delete_for_competition(
            "c-1",
            [ActivityEventType.ENROLLMENT_CONFIRMED, ActivityEventType.ENROLLED_IN_TOURNAMENT],
        )
        buzon = BuzonQueApunta()

        await avisa_lo_retirado(uow, buzon)

        assert [(a.user_id, a.kind, a.actor_id) for a in buzon.avisos] == [
            (ANA, PushKind.BADGE, None),
            (EVA, PushKind.BADGE, None),
        ]
        assert uow.activity_events.pop_withdrawn() == []

    async def test_competition_cancelled_badges_through_the_notices_transaction(self):
        """
        Given: Ana inscrita en Copa (su «ya estás inscrita» publicado)
        When: El torneo se cancela (borrado por competición, sin usuario)
        Then: Se encola el BADGE de Ana en la misma transacción
        """
        from datetime import date

        from src.modules.social.application.use_cases.publish_competition_notices_use_case import (
            PublishCompetitionNoticesUseCase,
            TournamentRef,
        )
        from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
            InMemoryUnitOfWork,
        )

        social = InMemorySocialUnitOfWork()
        buzon = BuzonQueApunta()
        avisos = PublishCompetitionNoticesUseCase(social, InMemoryUnitOfWork(), buzon)
        torneo = TournamentRef("c-1", "Copa", date(2026, 12, 5), date(2026, 12, 6), True)
        await avisos.enrolled(ANA, torneo, "enr-9", accepted_request=False)
        assert any(a.reason is PushReason.ENROLLMENT_CONFIRMED for a in buzon.avisos)
        buzon.avisos.clear()

        await avisos.tournament_cancelled("c-1")

        assert [(a.user_id, a.kind) for a in buzon.avisos] == [(ANA, PushKind.BADGE)]

    async def test_publishing_also_queues_what_was_withdrawn_in_its_transaction(self):
        """
        Given: Un aviso de Ana retirado en la misma transacción que publica otro de Luis
               (como `_sustituir`: se borra lo viejo y entra lo nuevo)
        When: Se publica
        Then: Además de la ALERT de Luis, el BADGE de Ana por lo retirado
        """
        uow = InMemorySocialUnitOfWork()
        await uow.activity_events.add_many(
            [_evento(ANA, ActivityEventType.ENROLLMENT_APPROVED, TORNEO, "c-7")]
        )
        await uow.activity_events.delete_from_source("c-7", [ActivityEventType.ENROLLMENT_APPROVED])
        buzon = BuzonQueApunta()

        await publica_y_avisa(
            uow, buzon, [_evento(LUIS, ActivityEventType.ENROLLMENT_APPROVED, TORNEO, "c-8")]
        )

        assert {(a.user_id, a.kind) for a in buzon.avisos} == {
            (ANA, PushKind.BADGE),
            (LUIS, PushKind.ALERT),
        }


class TestLoRetiradoEsDeSuTransaccion:
    @pytest.mark.parametrize("acaba", ["commit", "rollback"])
    async def test_what_was_withdrawn_is_forgotten_when_its_transaction_ends(self, acaba):
        """
        Given: Un aviso retirado sin avisar en una transacción
        When: La transacción confirma o se deshace
        Then: Ya no queda apuntado: no se cuela en el aviso de otra transacción posterior
        """
        uow = InMemorySocialUnitOfWork()
        await uow.activity_events.add_many(
            [_evento(ANA, ActivityEventType.ENROLLMENT_CONFIRMED, TORNEO, "c-1")]
        )
        with contextlib.suppress(_DeshaceError):
            async with uow:
                await uow.activity_events.delete_for_competition(
                    "c-1", [ActivityEventType.ENROLLMENT_CONFIRMED]
                )
                if acaba == "rollback":
                    raise _DeshaceError

        assert uow.activity_events.pop_withdrawn() == []


class _DeshaceError(Exception):
    """Para que la unidad de trabajo se deshaga."""


class TestLaInvitacionQueYaNoPideNada:
    """
    Una invitación contestada, retirada o cerrada baja el número de su invitado aunque no
    tuviera aviso en Actividad (la invitación cuenta por sí misma, ADR-063).
    """

    def _avisos(self):
        from src.modules.social.application.use_cases.publish_competition_notices_use_case import (
            PublishCompetitionNoticesUseCase,
        )
        from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
            InMemoryUnitOfWork,
        )

        buzon = BuzonQueApunta()
        return PublishCompetitionNoticesUseCase(
            InMemorySocialUnitOfWork(), InMemoryUnitOfWork(), buzon
        ), buzon

    @pytest.mark.parametrize("como", ["invitation_answered", "invitation_withdrawn"])
    async def test_answered_or_withdrawn_without_an_activity_row_still_badges(self, como):
        avisos, buzon = self._avisos()

        await getattr(avisos, como)(ANA, "inv-sin-aviso")

        assert [(a.user_id, a.kind) for a in buzon.avisos] == [(ANA, PushKind.BADGE)]

    async def test_closed_without_activity_rows_badges_every_invitee_once(self):
        avisos, buzon = self._avisos()

        await avisos.invitations_closed([(ANA, "inv-1"), (LUIS, "inv-2"), (ANA, "inv-3")])

        assert sorted(str(a.user_id.value) for a in buzon.avisos) == sorted(
            str(u.value) for u in (ANA, LUIS)
        )
        assert {a.kind for a in buzon.avisos} == {PushKind.BADGE}
