"""
Lo que hace Actividad cuando el creador reabre una partida rápida (API #146, ADR-065).

| Caso | Situación                                         | Resultado                                  |
|------|---------------------------------------------------|--------------------------------------------|
| A1   | Cómo acabó y los logros de la partida, de todos   | Retirados                                  |
| A2   | Lo de otra partida, y lo de un torneo con ese id  | Intacto                                    |
| A3   | Un logro retirado que vuelve al terminarla        | Con su fecha de antes (el apunte se queda) |
| A3b  | Cómo acabó, retirado y vuelto a publicar          | A su sitio: su fecha de antes (9 dic)      |
| A3c  | Cómo acabó, retirado oculto y vuelto visible      | Oculto y con su fecha, como los logros     |
| A3d  | Cómo acabó, publicado por primera vez             | Con la fecha que trae, como siempre        |
| A5   | El aviso «reabierta»                              | Solo para los avisados, SELF, con su campo |
| A6   | Los avisos al móvil                               | ALERT con actor el creador y la partida    |
| A7   | El creador y los demás jugadores                  | BADGE (su número cambia)                   |
| A8   | Una reapertura anterior                           | Su aviso se sustituye por el nuevo         |
| A9   | Encolar                                           | Una sola vez por transacción               |
"""

from datetime import datetime, timedelta

import pytest

from src.modules.social.application.dto.quick_match_reopening_dto import (
    ReopenQuickMatchActivityRequestDTO,
)
from src.modules.social.application.use_cases.reopen_quick_match_activity_use_case import (
    ReopenQuickMatchActivityUseCase,
)
from src.modules.social.domain.entities.activity_event import ActivityEvent
from src.modules.social.domain.repositories.activity_event_repository_interface import (
    ActivitySlice,
)
from src.modules.social.domain.value_objects.activity_audience import (
    ActivityAudience,
    audience_of,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from src.modules.user.domain.value_objects.aviso_push import PushKind, PushReason
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio

T = ActivityEventType
DIA = datetime(2026, 12, 6, 9, 0)
REABIERTA = datetime(2026, 12, 8, 10, 0)
ANA, BEA, CARLA = UserId.generate(), UserId.generate(), UserId.generate()
CAMPO = "6f1c2b9e-1d2c-4b8a-9f3e-2a1b3c4d5e6f"


class _Buzon:
    def __init__(self):
        self.tandas: list[list] = []
        self.traslados: dict[str, str] = {}

    async def encola(self, avisos):
        self.tandas.append(list(avisos))
        return len(avisos)

    async def traslada_origenes(self, de_a):
        self.traslados.update(de_a)


def _evento(tipo, origen="m", user=ANA, **payload) -> ActivityEvent:
    return ActivityEvent.create(
        user_id=user,
        type=tipo,
        occurred_at=DIA,
        source_match_id=origen,
        published_at=DIA + timedelta(minutes=1),
        payload=payload,
    )


def _evento_publicado(tipo, cuando, user=ANA) -> ActivityEvent:
    return ActivityEvent.create(
        user_id=user, type=tipo, occurred_at=DIA, source_match_id="m", published_at=cuando
    )


async def _todos(uow, user) -> list[ActivityEvent]:
    return await uow.activity_events.find_in(
        [ActivitySlice(user_ids=(user,), types=frozenset(ActivityEventType))], 50
    )


async def _reabre(uow, buzon, cuando=REABIERTA, avisados=(BEA,)):
    return await ReopenQuickMatchActivityUseCase(uow, buzon).execute(
        ReopenQuickMatchActivityRequestDTO(
            quick_match_id="m",
            golf_course_id=CAMPO,
            course_name="Real Montealegre",
            creator_id=ANA.value,
            creator_name="Ana",
            reopened_at=cuando,
            players=[ANA.value, BEA.value, CARLA.value],
            notified=[a.value for a in avisados],
        )
    )


class TestWithdrawing:
    async def test_a1_how_it_ended_and_its_achievements_go_for_everyone(self):
        uow = InMemorySocialUnitOfWork()
        await uow.activity_events.add_many(
            [
                _evento(T.QUICK_MATCH_FINISHED),
                _evento(T.BIRDIE),
                _evento(T.NEW_COURSE),
                _evento(T.QUICK_MATCH_FINISHED, user=BEA),
            ]
        )

        respuesta = await _reabre(uow, _Buzon())

        assert await _todos(uow, ANA) == []
        assert [e.type for e in await _todos(uow, BEA)] == [T.QUICK_MATCH_REOPENED]
        assert (respuesta.withdrawn, respuesta.notices) == (4, 1)

    async def test_a2_other_matches_and_tournament_events_stay(self):
        uow = InMemorySocialUnitOfWork()
        await uow.activity_events.add_many(
            [
                _evento(T.BIRDIE, origen="otra"),
                _evento(T.BIRDIE, from_tournament=True),
            ]
        )

        await _reabre(uow, _Buzon())

        assert {(e.type, e.source_match_id) for e in await _todos(uow, ANA)} == {
            (T.BIRDIE, "otra"),
            (T.BIRDIE, "m"),
        }

    async def test_a3_an_achievement_comes_back_with_its_date(self):
        uow = InMemorySocialUnitOfWork()
        await uow.activity_events.add_many([_evento(T.BIRDIE)])
        await _reabre(uow, _Buzon())

        otra_vez = ActivityEvent.create(
            user_id=ANA,
            type=T.BIRDIE,
            occurred_at=DIA,
            source_match_id="m",
            published_at=REABIERTA + timedelta(days=1),
        )
        await uow.activity_events.add_many([otra_vez])

        (birdie,) = [e for e in await _todos(uow, ANA) if e.type is T.BIRDIE]
        assert birdie.published_at == DIA + timedelta(minutes=1)

    async def test_a3b_how_it_ended_goes_back_to_its_place(self):
        """Terminada otra vez, a mano o sola, su resultado no sale como nuevo (9 dic 2026)."""
        uow = InMemorySocialUnitOfWork()
        await uow.activity_events.add_many([_evento(T.QUICK_MATCH_FINISHED)])
        await _reabre(uow, _Buzon())
        await _reabre(uow, _Buzon(), cuando=REABIERTA + timedelta(hours=1))

        await uow.activity_events.add_many(
            [_evento_publicado(T.QUICK_MATCH_FINISHED, REABIERTA + timedelta(days=1))]
        )

        (resultado,) = await _todos(uow, ANA)
        assert resultado.published_at == DIA + timedelta(minutes=1)
        assert resultado.occurred_at == DIA

    async def test_a3c_a_hidden_result_comes_back_hidden(self):
        """Como los logros: lo que estuvo oculto no se destapa (Agustín, 9 dic 2026)."""
        uow = InMemorySocialUnitOfWork()
        oculto = _evento(T.QUICK_MATCH_FINISHED)
        oculto.hide_from_friends()
        await uow.activity_events.add_many([oculto])
        await _reabre(uow, _Buzon())

        await uow.activity_events.add_many(
            [_evento_publicado(T.QUICK_MATCH_FINISHED, REABIERTA + timedelta(days=1))]
        )

        (resultado,) = await _todos(uow, ANA)
        assert resultado.visible_to_friends is False
        assert resultado.published_at == DIA + timedelta(minutes=1)

    async def test_a3d_a_first_publication_keeps_the_date_it_brings(self):
        """
        Given una partida sin nada retirado de ella / When se publica su resultado por
        primera vez / Then sale con la fecha que trae, como siempre.
        """
        uow = InMemorySocialUnitOfWork()
        await _reabre(uow, _Buzon(), avisados=())

        cuando = REABIERTA + timedelta(days=1)
        await uow.activity_events.add_many([_evento_publicado(T.QUICK_MATCH_FINISHED, cuando)])

        (resultado,) = await _todos(uow, ANA)
        assert resultado.published_at == cuando


class TestTheNotice:
    async def test_a5_only_for_those_told_and_only_for_them(self):
        uow = InMemorySocialUnitOfWork()

        await _reabre(uow, _Buzon())

        assert await _todos(uow, ANA) == []
        assert await _todos(uow, CARLA) == []
        (aviso,) = await _todos(uow, BEA)
        assert aviso.type is T.QUICK_MATCH_REOPENED
        assert aviso.source_match_id == "m"
        assert aviso.occurred_at == REABIERTA
        assert aviso.payload == {
            "golf_course_id": CAMPO,
            "course_name": "Real Montealegre",
            "player_id": str(ANA.value),
            "player_name": "Ana",
            "reopened_at": REABIERTA.isoformat(),
        }
        assert audience_of(T.QUICK_MATCH_REOPENED) is ActivityAudience.SELF
        # Sale de una partida rápida: la papelera lo esconde y el borrado lo olvida
        assert T.QUICK_MATCH_REOPENED.may_come_from_a_quick_match

    async def test_a8_a_new_reopening_replaces_the_old_notice(self):
        uow = InMemorySocialUnitOfWork()
        await _reabre(uow, _Buzon())

        await _reabre(uow, _Buzon(), cuando=REABIERTA + timedelta(days=1))

        (aviso,) = await _todos(uow, BEA)
        assert aviso.occurred_at == REABIERTA + timedelta(days=1)


class TestThePhone:
    async def test_a6_a7_a9_alert_for_the_told_badge_for_everyone_in_one_go(self):
        uow = InMemorySocialUnitOfWork()
        await uow.activity_events.add_many([_evento(T.QUICK_MATCH_FINISHED, user=CARLA)])
        buzon = _Buzon()

        await _reabre(uow, buzon)

        (tanda,) = buzon.tandas
        alertas = [a for a in tanda if a.kind is PushKind.ALERT]
        assert [(a.user_id, a.reason, a.actor_id) for a in alertas] == [
            (BEA, PushReason.QUICK_MATCH_REOPENED, ANA)
        ]
        assert dict(alertas[0].params) == {
            "quick_match_id": "m",
            "course_name": "Real Montealegre",
        }
        # También a quien recibe la alerta: si un bloqueo o el anti acoso la quitan, su
        # número tiene que cambiar igual (la partida vuelve a estar en juego)
        numeros = {a.user_id for a in tanda if a.kind is PushKind.BADGE}
        assert numeros == {ANA, BEA, CARLA}


class TestTheReplacedNotice:
    async def test_a8_pending_alerts_follow_the_new_notice(self):
        """
        CodeRabbit: la alerta aún por salir de la reapertura anterior (las horas de silencio)
        pasa al aviso nuevo; si no, al borrar el viejo se descartaría y, con el límite
        diario, el nuevo solo movería el número: Bea no se enteraría.
        """
        uow = InMemorySocialUnitOfWork()
        await _reabre(uow, _Buzon())
        (viejo,) = await _todos(uow, BEA)
        buzon = _Buzon()

        await _reabre(uow, buzon, cuando=REABIERTA + timedelta(hours=2))

        (nuevo,) = await _todos(uow, BEA)
        assert buzon.traslados == {str(viejo.id): str(nuevo.id)}

    async def test_a8_nothing_to_move_the_first_time(self):
        buzon = _Buzon()

        await _reabre(InMemorySocialUnitOfWork(), buzon)

        assert buzon.traslados == {}
