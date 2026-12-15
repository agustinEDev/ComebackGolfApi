"""
«Confirmar e iniciar» la partida que el asistente guardó sin empezar para los sitios de
WhatsApp (ADR-067, 15 dic 2026): `POST /quick-matches/start` con su mismo id.

| Caso | Situación                                          | Resultado                              |
|------|----------------------------------------------------|----------------------------------------|
| E1   | Pendiente con un sitio confirmado; se inicia con un| En juego: el sitio, el amigo y los     |
|      | amigo y sus anotadores                             | hándicaps fijados; `created`           |
| E2   | Reintento, ya en juego                             | La misma, `created` false              |
| E3   | Con un sitio sin confirmar                         | UnconfirmedSlotViolation; sigue sin    |
|      |                                                    | empezar                                |
| E4   | Pendiente de otro creador con ese id               | QuickMatchIdTakenError                 |
| E5   | Lo del alta de la petición                         | Manda el de la guardada                |
"""

from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.exceptions import QuickMatchIdTakenError
from src.modules.quick_match.application.use_cases.create_and_start_quick_match_use_case import (
    CreateAndStartQuickMatchUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    UnconfirmedSlotViolation,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat
from tests.unit.modules.quick_match.application.use_cases.test_create_and_start_quick_match_use_case import (
    _amigo,
    _jugadores,
    _peticion,
)

pytestmark = pytest.mark.asyncio


async def _pendiente(qm_uow, creator, course, confirmar=True):
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creator.id,
        golf_course_id=course.id,
        match_format=MatchFormat.FOURBALL,
        creator_tee_color=TeeColor.WHITE,
        creator_tee_gender=Gender.MALE,
    )
    partida.assign_team(partida.creator_participant_id, "A")
    sitio = ParticipantId(uuid4())
    partida.prepare_slot(sitio, team="B")
    if confirmar:
        partida.confirm_slot(sitio, "Juan", None, TeeColor.WHITE, Gender.MALE)
    async with qm_uow:
        await qm_uow.quick_matches.add(partida)
    return partida, sitio


def _caso(qm_uow, golf_course_uow, social_uow, user_uow):
    return CreateAndStartQuickMatchUseCase(qm_uow, golf_course_uow, social_uow, user_uow)


def _empezar(partida, creator, course, friends, **mas):
    return _peticion(
        creator,
        course,
        friends=[_amigo(f, team=t) for f, t in zip(friends, ("A", "B"), strict=False)],
        quick_match_id=partida.id.value,
        match_format="FOURBALL",
        creator_tee_color=None,
        creator_tee_gender=None,
        **mas,
    )


async def test_start_pending_completes_roster_and_starts(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    E1. Given la partida del asistente sin empezar, con un sitio de WhatsApp confirmado
    When: se inicia con su id, dos amigos y el creador anotando
    Then: en juego, con el sitio, los amigos y los hándicaps fijados; `created`
    """
    creator, friends, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=2)
    partida, sitio = await _pendiente(qm_uow, creator, course)

    resultado = await _caso(qm_uow, golf_course_uow, social_uow, user_uow).execute(
        _empezar(partida, creator, course, friends)
    )

    assert resultado.created is True
    assert resultado.quick_match.status == "IN_PROGRESS"
    ids = {p.participant_id for p in resultado.quick_match.participants}
    assert sitio.value in ids and {f.id.value for f in friends} <= ids
    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(partida.id)
    assert all(p.handicap_frozen for p in guardada.participants)


async def test_start_pending_retry_same_match_not_created(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    E2. Given la partida del asistente, ya iniciada
    When: se reintenta con el mismo id
    Then: la misma, `created` false
    """
    creator, friends, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=2)
    partida, _ = await _pendiente(qm_uow, creator, course)
    caso = _caso(qm_uow, golf_course_uow, social_uow, user_uow)
    await caso.execute(_empezar(partida, creator, course, friends))

    otra_vez = await caso.execute(_empezar(partida, creator, course, friends))

    assert otra_vez.created is False
    assert otra_vez.quick_match.id == partida.id.value


async def test_start_pending_with_unconfirmed_slot_raises(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    E3. Given la partida del asistente con un sitio sin confirmar
    When: se inicia
    Then: UnconfirmedSlotViolation, y sigue sin empezar
    """
    creator, friends, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=2)
    partida, _ = await _pendiente(qm_uow, creator, course, confirmar=False)

    with pytest.raises(UnconfirmedSlotViolation):
        await _caso(qm_uow, golf_course_uow, social_uow, user_uow).execute(
            _empezar(partida, creator, course, friends)
        )

    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(partida.id)
    assert guardada.status.is_pending()


async def test_start_pending_of_another_creator_raises(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    E4. Given la partida pendiente de Ana
    When: Bea inicia una con ese mismo id
    Then: QuickMatchIdTakenError
    """
    creator, _, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=0)
    otra, friends, _ = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=2)
    partida, _ = await _pendiente(qm_uow, creator, course)

    with pytest.raises(QuickMatchIdTakenError):
        await _caso(qm_uow, golf_course_uow, social_uow, user_uow).execute(
            _empezar(partida, otra, course, friends)
        )


async def test_start_pending_keeps_saved_settings(qm_uow, golf_course_uow, social_uow, user_uow):
    """
    E5. Given la partida del asistente (fourball, con la barra blanca del creador)
    When: se inicia con otro nombre en la petición
    Then: manda lo de la guardada: sigue sin nombre y fourball
    """
    creator, friends, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=2)
    partida, _ = await _pendiente(qm_uow, creator, course)

    resultado = await _caso(qm_uow, golf_course_uow, social_uow, user_uow).execute(
        _empezar(partida, creator, course, friends, name="Otra cosa")
    )

    assert (resultado.quick_match.name, resultado.quick_match.match_format) == (None, "FOURBALL")
