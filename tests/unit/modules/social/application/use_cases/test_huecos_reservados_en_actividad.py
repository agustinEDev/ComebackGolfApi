"""
Actividad de los huecos reservados de una partida rápida (ADR-066).

| Caso | Situación                                              | Resultado                         |
|------|--------------------------------------------------------|-----------------------------------|
| A1   | Resultado con `only_for`                               | Solo para él, con esa fecha       |
| A2   | Logros con `only_for`                                  | Solo los suyos                    |
| A3   | Fecha con la que se publicó la partida                 | La de su resultado; None sin nada |
| A4   | Publicar lo de quien ocupó el hueco de una terminada   | En su sitio, solo él, sin alerta  |
| A5   | Retirar lo de quien se libera                          | Solo lo suyo; dice su campo nuevo |
| A6   | Aviso al creador de quien ocupa un hueco               | Con el nombre del hueco           |
"""

from datetime import datetime
from uuid import uuid4

import pytest

from src.modules.golf_course.infrastructure.persistence.in_memory.in_memory_golf_course_unit_of_work import (
    InMemoryGolfCourseUnitOfWork,
)
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.infrastructure.persistence.in_memory.in_memory_quick_match_unit_of_work import (
    InMemoryQuickMatchUnitOfWork,
)
from src.modules.social.application.dto.invite_link_joined_dto import (
    PublishInviteLinkJoinedRequestDTO,
)
from src.modules.social.application.dto.withdraw_player_activity_dto import (
    WithdrawPlayerActivityRequestDTO,
)
from src.modules.social.application.use_cases.publish_invite_link_joined_use_case import (
    PublishInviteLinkJoinedUseCase,
)
from src.modules.social.application.use_cases.publish_quick_match_result_use_case import (
    PublishQuickMatchResultUseCase,
)
from src.modules.social.application.use_cases.withdraw_player_quick_match_activity_use_case import (
    WithdrawPlayerQuickMatchActivityUseCase,
)
from src.modules.social.domain.entities.activity_event import ActivityEvent
from src.modules.social.domain.repositories.activity_event_repository_interface import (
    ActivitySlice,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.social.infrastructure.adapters.quick_match_achievements_publisher import (
    QuickMatchAchievementsPublisher,
)
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from src.modules.user.domain.value_objects.aviso_push import PushKind, PushReason
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as InMemoryUserUnitOfWork,
)
from src.shared.domain.value_objects.scoring_format import ScoringFormat
from tests.unit.modules.social.application.use_cases.test_publish_quick_match_result_use_case import (
    _campo,
    _partida,
    _tarjeta,
    _user,
)
from tests.unit.modules.social.application.use_cases.test_publish_round_achievements_use_case import (
    _create_course,
    _played_match,
    _use_case,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
def social_uow():
    return InMemorySocialUnitOfWork()


@pytest.fixture
def qm_uow():
    return InMemoryQuickMatchUnitOfWork()


@pytest.fixture
def golf_course_uow():
    return InMemoryGolfCourseUnitOfWork()


@pytest.fixture
def user_uow():
    return InMemoryUserUnitOfWork()


FECHA = datetime(2026, 12, 6, 18, 0)


class _Buzon:
    def __init__(self):
        self.avisos: list = []
        self.sustituidas: dict = {}

    async def encola(self, avisos):
        self.avisos.extend(avisos)

    async def traslada_origenes(self, traslados):
        return None

    async def sustituye_alertas(self, sustituidas):
        self.sustituidas.update(sustituidas)


async def _todos(social_uow, *users):
    async with social_uow:
        return await social_uow.activity_events.find_in(
            [
                ActivitySlice(
                    user_ids=tuple(u.id for u in users), types=frozenset(ActivityEventType)
                )
            ],
            limit=100,
        )


async def _dos_jugadores(qm_uow, golf_course_uow, user_uow):
    ana, juan = await _user(user_uow, "Ana"), await _user(user_uow, "Juan")
    campo = await _campo(golf_course_uow, ana.id)
    partida = await _partida(
        qm_uow,
        campo,
        ana,
        [_tarjeta(4), _tarjeta(5)],
        otros=[QuickMatchParticipant.for_user(juan.id)],
    )
    return ana, juan, partida


async def test_result_only_for_publishes_only_for_him_with_that_date(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: una partida terminada de Ana y Juan
    When: se publica su resultado solo para Juan con la fecha de la partida
    Then: solo Juan lo tiene, con esa fecha (A1)
    """
    ana, juan, partida = await _dos_jugadores(qm_uow, golf_course_uow, user_uow)
    caso = PublishQuickMatchResultUseCase(social_uow, qm_uow, golf_course_uow, user_uow)

    publicados = await caso.execute(str(partida.id.value), published_at=FECHA, only_for=[juan.id])

    eventos = await _todos(social_uow, ana, juan)
    assert publicados == 1
    assert [(e.user_id, e.published_at) for e in eventos] == [(juan.id, FECHA)]


async def test_achievements_only_for_judge_only_his_round(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: una partida de Ana y Juan, los dos con un birdie
    When: se publican los logros solo para Juan
    Then: ninguno de Ana (A2)
    """
    ana, juan = await _user(user_uow, "Ana"), await _user(user_uow, "Juan")
    campo = await _create_course(golf_course_uow, ana.id)
    birdie = {**dict.fromkeys(range(1, 19), 4), 1: 3}
    partida = await _played_match(
        qm_uow,
        campo,
        ana,
        scores_by_hole=birdie,
        others=[QuickMatchParticipant.for_user(juan.id)],
        scoring_format=ScoringFormat.STABLEFORD,
    )

    await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(
        str(partida.id.value), published_at=FECHA, only_for=[juan.id]
    )

    eventos = await _todos(social_uow, ana, juan)
    assert eventos and {e.user_id for e in eventos} == {juan.id}


async def test_published_at_of_is_the_date_of_its_result(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: una partida publicada con fecha FECHA, y otra sin publicar
    When: se pregunta con qué fecha se publicó
    Then: FECHA; la otra, None (A3)
    """
    _, _, partida = await _dos_jugadores(qm_uow, golf_course_uow, user_uow)
    caso = PublishQuickMatchResultUseCase(social_uow, qm_uow, golf_course_uow, user_uow)
    await caso.execute(str(partida.id.value), published_at=FECHA)

    assert await caso.published_at_of(str(partida.id.value)) == FECHA
    assert await caso.published_at_of(str(uuid4())) is None


async def test_publish_claimed_goes_in_its_place_only_for_him_without_alert(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: la partida publicada con fecha FECHA para Ana (Juan aún no tenía cuenta en ella)
    When: se publica lo de Juan, que acaba de ocupar su hueco
    Then: su resultado sale con FECHA, Ana no recibe nada nuevo y a Juan no le suena (A4)
    """
    ana, juan, partida = await _dos_jugadores(qm_uow, golf_course_uow, user_uow)
    buzon = _Buzon()
    resultado = PublishQuickMatchResultUseCase(
        social_uow, qm_uow, golf_course_uow, user_uow, buzon=buzon
    )
    await resultado.execute(str(partida.id.value), published_at=FECHA, only_for=[ana.id])
    buzon.avisos.clear()
    logros = _use_case(social_uow, qm_uow, golf_course_uow, user_uow)
    publicador = QuickMatchAchievementsPublisher(logros, resultado)

    await publicador.publish_claimed(str(partida.id.value), juan.id, datetime(2026, 12, 9))

    eventos = [
        e
        for e in await _todos(social_uow, ana, juan)
        if e.type is ActivityEventType.QUICK_MATCH_FINISHED
    ]
    assert sorted((str(e.user_id.value), e.published_at) for e in eventos) == sorted(
        [(str(ana.id.value), FECHA), (str(juan.id.value), FECHA)]
    )
    assert all(a.kind is PushKind.BADGE for a in buzon.avisos)
    assert any(a.user_id == juan.id for a in buzon.avisos)


async def test_publish_claimed_without_previous_publication_uses_finish(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: una partida terminada sin nada publicado
    When: se publica lo de Juan, que ocupó su hueco
    Then: con la fecha del fin que se le da (A4)
    """
    _, juan, partida = await _dos_jugadores(qm_uow, golf_course_uow, user_uow)
    resultado = PublishQuickMatchResultUseCase(social_uow, qm_uow, golf_course_uow, user_uow)
    publicador = QuickMatchAchievementsPublisher(
        _use_case(social_uow, qm_uow, golf_course_uow, user_uow), resultado
    )
    fin = datetime(2026, 12, 9, 10, 0)

    await publicador.publish_claimed(str(partida.id.value), juan.id, fin)

    (evento,) = [
        e
        for e in await _todos(social_uow, juan)
        if e.type is ActivityEventType.QUICK_MATCH_FINISHED
    ]
    assert evento.published_at == fin


async def test_withdraw_player_removes_only_his_and_reports_new_course(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: la partida publicada para Ana y Juan, y un «campo nuevo» de Juan por ella
    When: se retira lo de Juan
    Then: Ana conserva lo suyo; Juan nada de esa partida; dice que tenía campo nuevo (A5)
    """
    ana, juan, partida = await _dos_jugadores(qm_uow, golf_course_uow, user_uow)
    origen = str(partida.id.value)
    await PublishQuickMatchResultUseCase(social_uow, qm_uow, golf_course_uow, user_uow).execute(
        origen, published_at=FECHA
    )
    async with social_uow:
        await social_uow.activity_events.add_many(
            [
                ActivityEvent.create(
                    user_id=juan.id,
                    type=ActivityEventType.NEW_COURSE,
                    occurred_at=FECHA,
                    source_match_id=origen,
                    payload={"golf_course_id": str(partida.golf_course_id.value)},
                )
            ]
        )
    buzon = _Buzon()
    caso = WithdrawPlayerQuickMatchActivityUseCase(social_uow, buzon)

    async with social_uow:
        campo_nuevo = (
            await caso.execute(
                WithdrawPlayerActivityRequestDTO(quick_match_id=origen, player_id=juan.id.value)
            )
        ).had_new_course

    assert campo_nuevo is True
    assert [e.user_id for e in await _todos(social_uow, ana, juan)] == [ana.id]
    assert any(a.user_id == juan.id and a.kind is PushKind.BADGE for a in buzon.avisos)


async def test_withdraw_player_without_new_course_says_so(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: la partida publicada para los dos, sin campo nuevo de Juan
    When: se retira lo de Juan
    Then: False (A5)
    """
    _, juan, partida = await _dos_jugadores(qm_uow, golf_course_uow, user_uow)
    await PublishQuickMatchResultUseCase(social_uow, qm_uow, golf_course_uow, user_uow).execute(
        str(partida.id.value)
    )

    async with social_uow:
        campo_nuevo = (
            await WithdrawPlayerQuickMatchActivityUseCase(social_uow, _Buzon()).execute(
                WithdrawPlayerActivityRequestDTO(
                    quick_match_id=str(partida.id.value), player_id=juan.id.value
                )
            )
        ).had_new_course

    assert campo_nuevo is False


def _aviso(creador, jugador):
    return PublishInviteLinkJoinedRequestDTO(
        creator_id=creador.id.value,
        player_id=jugador.id.value,
        target_kind="QUICK_MATCH",
        target_id=uuid4(),
        course_name="La Reserva",
        slot_name="Juan Pérez",
    )


async def test_claim_notice_carries_the_slot_name(social_uow, user_uow):
    """
    Given: Juan ocupa el hueco «Juan Pérez» de la partida de Ana
    When: se avisa a Ana
    Then: el aviso lleva el nombre del hueco y suena (A6)
    """
    ana, juan, buzon = await _user(user_uow, "Ana"), await _user(user_uow, "Juan"), _Buzon()

    await PublishInviteLinkJoinedUseCase(social_uow, user_uow, buzon).execute(_aviso(ana, juan))

    (evento,) = await _todos(social_uow, ana)
    assert evento.type is ActivityEventType.INVITE_LINK_SLOT_CLAIMED
    assert evento.payload["slot_name"] == "Juan Pérez"
    assert [(a.kind, a.reason) for a in buzon.avisos] == [
        (PushKind.ALERT, PushReason.INVITE_LINK_SLOT_CLAIMED)
    ]
    assert buzon.avisos[0].actor_id == juan.id


async def test_published_at_of_takes_the_oldest(social_uow, qm_uow, golf_course_uow, user_uow):
    """
    Given: el resultado de Ana publicado con FECHA y el de Juan, después, con otra
    When: se pregunta con qué fecha se publicó la partida
    Then: la más antigua (A3)
    """
    ana, juan, partida = await _dos_jugadores(qm_uow, golf_course_uow, user_uow)
    caso = PublishQuickMatchResultUseCase(social_uow, qm_uow, golf_course_uow, user_uow)
    await caso.execute(str(partida.id.value), published_at=FECHA, only_for=[ana.id])
    await caso.execute(
        str(partida.id.value), published_at=datetime(2026, 12, 8), only_for=[juan.id]
    )

    assert await caso.published_at_of(str(partida.id.value)) == FECHA


async def test_publish_claimed_does_not_publish_others_achievements(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: una partida terminada de Ana y Juan, los dos con un birdie, sin nada publicado
    When: se publica lo de Juan, que ocupó su hueco
    Then: ningún logro de Ana (A4)
    """
    ana, juan = await _user(user_uow, "Ana"), await _user(user_uow, "Juan")
    campo = await _create_course(golf_course_uow, ana.id)
    partida = await _played_match(
        qm_uow,
        campo,
        ana,
        scores_by_hole={**dict.fromkeys(range(1, 19), 4), 1: 3},
        others=[QuickMatchParticipant.for_user(juan.id)],
        scoring_format=ScoringFormat.STABLEFORD,
    )
    publicador = QuickMatchAchievementsPublisher(
        _use_case(social_uow, qm_uow, golf_course_uow, user_uow),
        PublishQuickMatchResultUseCase(social_uow, qm_uow, golf_course_uow, user_uow),
    )

    await publicador.publish_claimed(str(partida.id.value), juan.id, FECHA)

    eventos = await _todos(social_uow, ana, juan)
    assert eventos and {e.user_id for e in eventos} == {juan.id}


async def test_withdraw_player_ignores_others_new_course(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: un «campo nuevo» de Ana por la partida, ninguno de Juan
    When: se retira lo de Juan
    Then: False: el de Ana no es suyo, y Ana lo conserva (A5)
    """
    ana, juan, partida = await _dos_jugadores(qm_uow, golf_course_uow, user_uow)
    origen = str(partida.id.value)
    async with social_uow:
        await social_uow.activity_events.add_many(
            [
                ActivityEvent.create(
                    user_id=ana.id,
                    type=ActivityEventType.NEW_COURSE,
                    occurred_at=FECHA,
                    source_match_id=origen,
                    payload={"golf_course_id": str(partida.golf_course_id.value)},
                )
            ]
        )

    async with social_uow:
        campo_nuevo = (
            await WithdrawPlayerQuickMatchActivityUseCase(social_uow, _Buzon()).execute(
                WithdrawPlayerActivityRequestDTO(quick_match_id=origen, player_id=juan.id.value)
            )
        ).had_new_course

    assert campo_nuevo is False
    assert [e.user_id for e in await _todos(social_uow, ana)] == [ana.id]


async def test_claiming_again_after_release_does_not_ring_again(social_uow, user_uow):
    """
    Given: Juan ocupó su hueco (sonó) y Ana se lo liberó
    When: lo vuelve a ocupar
    Then: el aviso se renueva sin volver a sonar (anti acoso)
    """
    ana, juan, buzon = await _user(user_uow, "Ana"), await _user(user_uow, "Juan"), _Buzon()
    caso = PublishInviteLinkJoinedUseCase(social_uow, user_uow, buzon)
    aviso = _aviso(ana, juan)
    await caso.execute(aviso)
    buzon.avisos.clear()

    await caso.execute(aviso)

    assert len(await _todos(social_uow, ana)) == 1
    assert [a.kind for a in buzon.avisos] == [PushKind.BADGE]


async def test_join_and_claim_are_separate_notices(social_uow, user_uow):
    """
    Given: Juan entró en una plaza libre de la partida de Ana
    When: un aviso de entrar sin hueco
    Then: es el de siempre, INVITE_LINK_JOINED, sin nombre de hueco
    """
    ana, juan, buzon = await _user(user_uow, "Ana"), await _user(user_uow, "Juan"), _Buzon()
    sin_hueco = _aviso(ana, juan).model_copy(update={"slot_name": None})

    await PublishInviteLinkJoinedUseCase(social_uow, user_uow, buzon).execute(sin_hueco)

    (evento,) = await _todos(social_uow, ana)
    assert evento.type is ActivityEventType.INVITE_LINK_JOINED
    assert "slot_name" not in evento.payload
    assert buzon.avisos[0].reason is PushReason.INVITE_LINK_JOINED


async def test_result_names_a_first_name_only_slot_by_its_name(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: un individual de Ana contra el hueco «Juan», sin apellido ni ocupar
    When: se publica cómo acabó
    Then: su rival sale como «Juan», sin nada detrás (D5)
    """
    from src.shared.domain.value_objects.match_format import MatchFormat

    ana = await _user(user_uow, "Ana")
    campo = await _campo(golf_course_uow, ana.id)
    partida = await _partida(
        qm_uow,
        campo,
        ana,
        [_tarjeta(4), _tarjeta(4)],
        otros=[QuickMatchParticipant.for_guest("Juan", None, reserved_for_link=True)],
        scoring_format=None,
        match_format=MatchFormat.SINGLES,
    )

    await PublishQuickMatchResultUseCase(social_uow, qm_uow, golf_course_uow, user_uow).execute(
        str(partida.id.value)
    )

    (evento,) = await _todos(social_uow, ana)
    assert evento.payload["opponents"] == [{"user_id": None, "name": "Juan"}]


async def _individual_contra_el_hueco(social_uow, qm_uow, golf_course_uow, user_uow, buzon):
    """Ana contra el hueco «Juan Pérez», terminada y publicada con FECHA."""
    from src.shared.domain.value_objects.match_format import MatchFormat

    ana = await _user(user_uow, "Ana")
    campo = await _campo(golf_course_uow, ana.id)
    hueco = QuickMatchParticipant.for_guest("Juan", "Pérez", reserved_for_link=True)
    partida = await _partida(
        qm_uow,
        campo,
        ana,
        [_tarjeta(4), _tarjeta(5)],
        otros=[hueco],
        scoring_format=None,
        match_format=MatchFormat.SINGLES,
    )
    caso = PublishQuickMatchResultUseCase(
        social_uow, qm_uow, golf_course_uow, user_uow, buzon=buzon
    )
    await caso.execute(str(partida.id.value), published_at=FECHA)
    (antes,) = await _todos(social_uow, ana)
    return ana, partida, hueco, caso, antes


async def _ocupa(qm_uow, partida, hueco, juan):
    from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    async with qm_uow:
        leida = await qm_uow.quick_matches.find_by_id(partida.id)
        leida.claim_slot(hueco.participant_id, juan.id, uuid4(), ahora_utc_sin_zona())
        await qm_uow.quick_match_hole_scores.reassign_participant(
            partida.id, hueco.participant_id, ParticipantId(juan.id.value)
        )
        await qm_uow.quick_matches.update(leida)
    return leida


async def test_rewrite_after_claim_names_his_account_in_place_without_notices(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: el resultado de Ana publicado con su rival «Juan Pérez», el invitado
    When: Juan ocupa el hueco y se reescriben los resultados de los demás
    Then: el de Ana nombra su cuenta, con el mismo id y la misma fecha; ni un aviso, y
          a Juan no se le crea nada (R2)
    """
    buzon = _Buzon()
    ana, partida, hueco, caso, antes = await _individual_contra_el_hueco(
        social_uow, qm_uow, golf_course_uow, user_uow, buzon
    )
    juan = await _user(user_uow, "Juan")
    await _ocupa(qm_uow, partida, hueco, juan)
    buzon.avisos.clear()

    await caso.rewrite(str(partida.id.value))

    (despues,) = await _todos(social_uow, ana)
    assert (despues.id, despues.published_at) == (antes.id, antes.published_at)
    assert antes.payload["opponents"] == [{"user_id": None, "name": "Juan Pérez"}]
    assert despues.payload["opponents"] == [{"user_id": str(juan.id.value), "name": None}]
    assert await _todos(social_uow, juan) == []
    assert buzon.avisos == []


async def test_rewrite_after_release_names_the_guest_again(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: Juan ocupó el hueco y el resultado de Ana ya le nombra por su cuenta
    When: Ana lo libera y se reescriben los resultados
    Then: el de Ana vuelve a decir «Juan Pérez», el invitado (R2)
    """
    from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    ana, partida, hueco, caso, _ = await _individual_contra_el_hueco(
        social_uow, qm_uow, golf_course_uow, user_uow, _Buzon()
    )
    juan = await _user(user_uow, "Juan")
    await _ocupa(qm_uow, partida, hueco, juan)
    await caso.rewrite(str(partida.id.value))
    async with qm_uow:
        leida = await qm_uow.quick_matches.find_by_id(partida.id)
        leida.release_slot(ParticipantId(juan.id.value), ahora_utc_sin_zona())
        await qm_uow.quick_match_hole_scores.reassign_participant(
            partida.id, ParticipantId(juan.id.value), hueco.participant_id
        )
        await qm_uow.quick_matches.update(leida)

    await caso.rewrite(str(partida.id.value))

    (despues,) = await _todos(social_uow, ana)
    assert despues.payload["opponents"] == [{"user_id": None, "name": "Juan Pérez"}]


async def test_publish_claimed_also_rewrites_the_others(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: el resultado de Ana con el invitado de rival, y Juan que ocupa el hueco
    When: se publica lo de Juan
    Then: Juan tiene el suyo y el de Ana ya le nombra por su cuenta (R2)
    """
    ana, partida, hueco, caso, _ = await _individual_contra_el_hueco(
        social_uow, qm_uow, golf_course_uow, user_uow, _Buzon()
    )
    juan = await _user(user_uow, "Juan")
    await _ocupa(qm_uow, partida, hueco, juan)
    publicador = QuickMatchAchievementsPublisher(
        _use_case(social_uow, qm_uow, golf_course_uow, user_uow), caso
    )

    await publicador.publish_claimed(str(partida.id.value), juan.id, FECHA)

    (de_ana,) = await _todos(social_uow, ana)
    assert de_ana.payload["opponents"] == [{"user_id": str(juan.id.value), "name": None}]
    assert (
        len(
            [
                e
                for e in await _todos(social_uow, juan)
                if e.type is ActivityEventType.QUICK_MATCH_FINISHED
            ]
        )
        == 1
    )


async def test_rewrite_of_a_reopened_match_changes_nothing(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: el resultado de Ana publicado, Juan en el hueco y la partida reabierta
    When: se reescriben los resultados
    Then: nada: ya no está terminada con el mismo fin (R2)
    """
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    ana, partida, hueco, caso, antes = await _individual_contra_el_hueco(
        social_uow, qm_uow, golf_course_uow, user_uow, _Buzon()
    )
    juan = await _user(user_uow, "Juan")
    leida = await _ocupa(qm_uow, partida, hueco, juan)
    async with qm_uow:
        leida.reopen(ahora_utc_sin_zona())
        await qm_uow.quick_matches.update(leida)

    await caso.rewrite(str(partida.id.value))
    (despues,) = await _todos(social_uow, ana)
    assert despues.payload == antes.payload


@pytest.mark.parametrize("primero_con_hueco", [False, True])
async def test_join_then_claim_or_back_is_one_notice_ringing_once(
    social_uow, user_uow, primero_con_hueco
):
    """
    Given: Juan entró en la partida de Ana (en una plaza libre o en un hueco) y salió
    When: vuelve a entrar de la otra forma
    Then: un solo aviso, el último, y el segundo no suena (anti acoso)
    """
    ana, juan, buzon = await _user(user_uow, "Ana"), await _user(user_uow, "Juan"), _Buzon()
    con_hueco = _aviso(ana, juan)
    sin_hueco = con_hueco.model_copy(update={"slot_name": None})
    primero, segundo = (con_hueco, sin_hueco) if primero_con_hueco else (sin_hueco, con_hueco)
    caso = PublishInviteLinkJoinedUseCase(social_uow, user_uow, buzon)
    await caso.execute(primero)
    buzon.avisos.clear()

    await caso.execute(segundo)

    (evento,) = await _todos(social_uow, ana)
    esperado = (
        ActivityEventType.INVITE_LINK_SLOT_CLAIMED
        if segundo.slot_name
        else ActivityEventType.INVITE_LINK_JOINED
    )
    assert evento.type is esperado
    assert [a.kind for a in buzon.avisos] == [PushKind.BADGE]


async def _libera(qm_uow, partida, hueco, juan):
    from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    async with qm_uow:
        leida = await qm_uow.quick_matches.find_by_id(partida.id)
        leida.release_slot(ParticipantId(juan.id.value), ahora_utc_sin_zona())
        await qm_uow.quick_match_hole_scores.reassign_participant(
            partida.id, ParticipantId(juan.id.value), hueco.participant_id
        )
        await qm_uow.quick_matches.update(leida)


def _libera_al_sellar(monkeypatch, modulo, qm_uow, partida, hueco, juan):
    """Libera el hueco justo antes de escribir: ya calculado lo que se publica."""
    original = modulo.stamp_for_publication

    async def _y_le_liberan(user_uow, eventos, published_at=None):
        await _libera(qm_uow, partida, hueco, juan)
        return await original(user_uow, eventos, published_at)

    monkeypatch.setattr(modulo, "stamp_for_publication", _y_le_liberan)


async def test_result_of_who_was_released_meanwhile_is_not_written(
    social_uow, qm_uow, golf_course_uow, user_uow, monkeypatch
):
    """
    Given: Juan ocupó el hueco de una terminada y se publica lo suyo
    When: el creador lo libera entre calcularlo y escribirlo
    Then: no se le escribe nada: con la partida bloqueada ya no está en ella (R3)
    """
    from src.modules.social.application.use_cases import (
        publish_quick_match_result_use_case as modulo,
    )

    _, partida, hueco, caso, _ = await _individual_contra_el_hueco(
        social_uow, qm_uow, golf_course_uow, user_uow, _Buzon()
    )
    juan = await _user(user_uow, "Juan")
    await _ocupa(qm_uow, partida, hueco, juan)
    _libera_al_sellar(monkeypatch, modulo, qm_uow, partida, hueco, juan)

    assert await caso.execute(str(partida.id.value), published_at=FECHA, only_for=[juan.id]) == 0
    assert await _todos(social_uow, juan) == []


async def test_achievements_of_who_was_released_meanwhile_are_not_written(
    social_uow, qm_uow, golf_course_uow, user_uow, monkeypatch
):
    """
    Given: Juan ocupó el hueco de una terminada (su primera vez en el campo)
    When: el creador lo libera entre calcular sus logros y escribirlos
    Then: ni su «campo nuevo»: con la partida bloqueada ya no está en ella (R3)
    """
    from src.modules.social.application.use_cases import (
        publish_round_achievements_use_case as modulo,
    )

    _, partida, hueco, _, _ = await _individual_contra_el_hueco(
        social_uow, qm_uow, golf_course_uow, user_uow, _Buzon()
    )
    juan = await _user(user_uow, "Juan")
    await _ocupa(qm_uow, partida, hueco, juan)
    _libera_al_sellar(monkeypatch, modulo, qm_uow, partida, hueco, juan)

    publicados = await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(
        str(partida.id.value), published_at=FECHA, only_for=[juan.id]
    )

    assert publicados == 0 and await _todos(social_uow, juan) == []


async def test_stale_rewrite_does_not_overwrite_the_right_one(
    social_uow, qm_uow, golf_course_uow, user_uow, monkeypatch
):
    """
    Given: Juan en el hueco y una reescritura en marcha (con la partida ya leída, o no)
    When: Ana lo libera (y reescribe) justo antes de que esa reescritura tome el bloqueo
    Then: al final el resultado de Ana nombra al invitado: lo que se escribe se calcula
          con la partida releída bajo el bloqueo (R4)
    """
    ana, partida, hueco, caso, _ = await _individual_contra_el_hueco(
        social_uow, qm_uow, golf_course_uow, user_uow, _Buzon()
    )
    juan = await _user(user_uow, "Juan")
    await _ocupa(qm_uow, partida, hueco, juan)
    await caso.rewrite(str(partida.id.value))
    repo = qm_uow.quick_matches
    original = repo.find_by_id_for_update
    liberado: list[int] = []

    async def _y_justo_antes_la_liberan(quick_match_id):
        if not liberado:
            liberado.append(1)
            await _libera(qm_uow, partida, hueco, juan)
        return await original(quick_match_id)

    monkeypatch.setattr(repo, "find_by_id_for_update", _y_justo_antes_la_liberan)

    await caso.rewrite(str(partida.id.value))

    (de_ana,) = await _todos(social_uow, ana)
    assert liberado == [1]
    assert de_ana.payload["opponents"] == [{"user_id": None, "name": "Juan Pérez"}]


async def test_rewrite_opens_no_unit_of_work_inside_its_transaction(
    social_uow, qm_uow, golf_course_uow, user_uow, monkeypatch
):
    """
    Given: Juan en el hueco de una terminada publicada
    When: se reescriben los resultados
    Then: no abre ninguna unidad de trabajo de partidas dentro de la suya: al cerrarse
          confirmaría y soltaría el bloqueo antes de escribir (R4)
    """
    _, partida, hueco, caso, _ = await _individual_contra_el_hueco(
        social_uow, qm_uow, golf_course_uow, user_uow, _Buzon()
    )
    juan = await _user(user_uow, "Juan")
    await _ocupa(qm_uow, partida, hueco, juan)
    clase = type(qm_uow)
    original = clase.__aenter__
    abiertas: list[int] = []

    async def _apunta(self):
        abiertas.append(1)
        return await original(self)

    monkeypatch.setattr(clase, "__aenter__", _apunta)

    await caso.rewrite(str(partida.id.value))

    assert abiertas == []


async def _individual_sin_publicar(qm_uow, golf_course_uow, user_uow):
    """Ana contra el hueco «Juan Pérez», terminada y SIN publicar todavía."""
    from src.shared.domain.value_objects.match_format import MatchFormat

    ana = await _user(user_uow, "Ana")
    campo = await _campo(golf_course_uow, ana.id)
    hueco = QuickMatchParticipant.for_guest("Juan", "Pérez", reserved_for_link=True)
    partida = await _partida(
        qm_uow,
        campo,
        ana,
        [_tarjeta(4), _tarjeta(5)],
        otros=[hueco],
        scoring_format=None,
        match_format=MatchFormat.SINGLES,
    )
    return ana, partida, hueco


def _al_sellar(monkeypatch, cambio):
    """Hace `cambio` justo antes de escribir: ya calculado lo que se publica."""
    from src.modules.social.application.use_cases import (
        publish_quick_match_result_use_case as modulo,
    )

    original = modulo.stamp_for_publication
    hecho: list[int] = []

    async def _y_cambia(user_uow, eventos, published_at=None):
        if not hecho:
            hecho.append(1)
            await cambio()
        return await original(user_uow, eventos, published_at)

    monkeypatch.setattr(modulo, "stamp_for_publication", _y_cambia)
    return hecho


async def test_result_published_while_someone_claims_names_his_account(
    social_uow, qm_uow, golf_course_uow, user_uow, monkeypatch
):
    """
    Given: se publica cómo acabó el individual de Ana contra el hueco (aún invitado)
    When: Juan lo ocupa entre calcularlo y escribirlo
    Then: el resultado de Ana nace con su rival ya con cuenta: se calcula otra vez con la
          partida releída bajo el bloqueo (R5)
    """
    ana, partida, hueco = await _individual_sin_publicar(qm_uow, golf_course_uow, user_uow)
    juan = await _user(user_uow, "Juan")
    hecho = _al_sellar(monkeypatch, lambda: _ocupa(qm_uow, partida, hueco, juan))
    caso = PublishQuickMatchResultUseCase(social_uow, qm_uow, golf_course_uow, user_uow)

    await caso.execute(str(partida.id.value), only_for=[ana.id])

    (de_ana,) = await _todos(social_uow, ana)
    assert hecho == [1]
    assert de_ana.payload["opponents"] == [{"user_id": str(juan.id.value), "name": None}]
    # Y entero, golpes incluidos, como lo calcula una reescritura de ahora: nada viejo
    await caso.rewrite(str(partida.id.value))
    (reescrito,) = await _todos(social_uow, ana)
    assert reescrito.payload == de_ana.payload


async def test_result_published_while_someone_is_released_names_the_guest(
    social_uow, qm_uow, golf_course_uow, user_uow, monkeypatch
):
    """
    Given: Juan ocupó el hueco y se publica cómo acabó (para Ana)
    When: Ana lo libera entre calcularlo y escribirlo
    Then: el resultado de Ana nace con el invitado de rival, no con la cuenta liberada (R5)
    """
    ana, partida, hueco = await _individual_sin_publicar(qm_uow, golf_course_uow, user_uow)
    juan = await _user(user_uow, "Juan")
    await _ocupa(qm_uow, partida, hueco, juan)
    hecho = _al_sellar(monkeypatch, lambda: _libera(qm_uow, partida, hueco, juan))

    await PublishQuickMatchResultUseCase(social_uow, qm_uow, golf_course_uow, user_uow).execute(
        str(partida.id.value), only_for=[ana.id]
    )

    (de_ana,) = await _todos(social_uow, ana)
    assert hecho == [1]
    assert de_ana.payload["opponents"] == [{"user_id": None, "name": "Juan Pérez"}]


def _solicitud(creador, jugador):
    return PublishInviteLinkJoinedRequestDTO(
        creator_id=creador.id.value,
        player_id=jugador.id.value,
        target_kind="COMPETITION",
        target_id=uuid4(),
        target_name="Copa de Invierno",
        pending_approval=True,
    )


async def test_entry_request_notice_rings_once_with_its_own_type(social_uow, user_uow):
    """
    Given: Juan pide entrar en la Copa de Ana por el enlace que pide aprobar
    When: se avisa a Ana; y Juan lo pide otra vez
    Then: un aviso INVITE_LINK_ENTRY_REQUESTED con Juan de actor que suena la primera vez;
          la segunda, el mismo aviso y solo el número (anti acoso) (S1)
    """
    ana, juan, buzon = await _user(user_uow, "Ana"), await _user(user_uow, "Juan"), _Buzon()
    caso = PublishInviteLinkJoinedUseCase(social_uow, user_uow, buzon)
    solicitud = _solicitud(ana, juan)

    await caso.execute(solicitud)
    primera = list(buzon.avisos)
    buzon.avisos.clear()
    await caso.execute(solicitud)

    (evento,) = await _todos(social_uow, ana)
    assert evento.type is ActivityEventType.INVITE_LINK_ENTRY_REQUESTED
    assert evento.payload["competition_name"] == "Copa de Invierno"
    assert [(a.kind, a.reason, a.actor_id) for a in primera] == [
        (PushKind.ALERT, PushReason.INVITE_LINK_ENTRY_REQUESTED, juan.id)
    ]
    assert [a.kind for a in buzon.avisos] == [PushKind.BADGE]
