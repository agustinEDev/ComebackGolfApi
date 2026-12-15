"""
Quitar el hueco de un invitado por WhatsApp anula su enlace personal (ADR-067).

| Caso | Situación                                          | Resultado                            |
|------|----------------------------------------------------|--------------------------------------|
| Q1   | El creador quita un hueco libre                    | Se anula su enlace, en la misma      |
|      |                                                    | transacción                          |
| Q2   | Quita a quien lo ocupó (vuelve el hueco), a un     | No se anula nada                     |
|      | invitado normal, o se va un jugador                |                                      |
| Q3   | Cualquier quitar                                   | Bloquea antes el enlace de ese       |
|      |                                                    | participante (el orden de entrar)    |
| Q4   | Quien no es el creador ni el propio jugador        | NotAuthorizedToRemoveError sin       |
|      |                                                    | bloquear nada                        |
"""

from uuid import uuid4

import pytest

from src.modules.quick_match.application.dto.quick_match_dto import RemoveParticipantRequestDTO
from src.modules.quick_match.application.ports.enlaces_de_los_huecos_interface import (
    IEnlacesDeLosHuecos,
)
from src.modules.quick_match.application.use_cases.remove_participant_use_case import (
    RemoveParticipantUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.shared.domain.value_objects.scoring_format import ScoringFormat
from tests.unit.modules.quick_match.conftest import create_golf_course, create_user

pytestmark = pytest.mark.asyncio


class _Enlaces(IEnlacesDeLosHuecos):
    def __init__(self):
        self.anulados: list = []
        self.orden: list = []

    async def bloquea_el_del_hueco(self, quick_match_id, participant_id):
        self.orden.append(("bloquea", participant_id))

    async def anula_el_del_hueco(self, quick_match_id, participant_id):
        self.anulados.append((quick_match_id, participant_id))
        self.orden.append(("anula", participant_id))


async def _partida(qm_uow, golf_course_uow, creador):
    campo = await create_golf_course(golf_course_uow, creador)
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creador,
        golf_course_id=campo.id,
        scoring_format=ScoringFormat.STABLEFORD,
    )
    hueco = QuickMatchParticipant.for_guest("Juan", None, reserved_for_link=True)
    normal = QuickMatchParticipant.for_guest("Eva", "Gil")
    partida.add_participant(hueco)
    partida.add_participant(normal)
    async with qm_uow:
        await qm_uow.quick_matches.add(partida)
    return partida, hueco, normal


def _quita(partida, quien, objetivo):
    return RemoveParticipantRequestDTO(
        quick_match_id=partida.id.value,
        requester_id=quien.value,
        target_participant_id=objetivo,
    )


async def test_removing_a_free_slot_revokes_its_personal_link(qm_uow, golf_course_uow, user_uow):
    """Q1"""
    creador = await create_user(user_uow, "q1@test.com")
    partida, hueco, _ = await _partida(qm_uow, golf_course_uow, creador.id)
    enlaces = _Enlaces()

    await RemoveParticipantUseCase(qm_uow, user_uow, enlaces).execute(
        _quita(partida, creador.id, hueco.participant_id.value)
    )

    assert enlaces.anulados == [(partida.id.value, hueco.participant_id.value)]
    # Q3: primero se bloquea su enlace, luego (con la partida) se anula
    assert enlaces.orden == [
        ("bloquea", hueco.participant_id.value),
        ("anula", hueco.participant_id.value),
    ]


async def test_removing_anyone_else_revokes_nothing(qm_uow, golf_course_uow, user_uow):
    """Q2"""
    creador = await create_user(user_uow, "q2@test.com")
    juan = await create_user(user_uow, "q2j@test.com")
    partida, hueco, normal = await _partida(qm_uow, golf_course_uow, creador.id)
    partida.claim_slot(hueco.participant_id, juan.id, uuid4(), partida.created_at)
    async with qm_uow:
        await qm_uow.quick_matches.update(partida)
    enlaces = _Enlaces()
    caso = RemoveParticipantUseCase(qm_uow, user_uow, enlaces)

    await caso.execute(_quita(partida, creador.id, juan.id.value))
    await caso.execute(_quita(partida, creador.id, normal.participant_id.value))

    assert enlaces.anulados == []
    assert [accion for accion, _ in enlaces.orden] == ["bloquea", "bloquea"]


async def test_someone_else_is_refused_before_locking_anything(qm_uow, golf_course_uow, user_uow):
    """Q4"""
    from src.modules.quick_match.application.exceptions import NotAuthorizedToRemoveError

    creador = await create_user(user_uow, "q4@test.com")
    otro = await create_user(user_uow, "q4o@test.com")
    partida, hueco, _ = await _partida(qm_uow, golf_course_uow, creador.id)
    enlaces = _Enlaces()

    with pytest.raises(NotAuthorizedToRemoveError):
        await RemoveParticipantUseCase(qm_uow, user_uow, enlaces).execute(
            _quita(partida, otro.id, hueco.participant_id.value)
        )

    assert enlaces.orden == []
