"""
La partida que el asistente guarda sin empezar para invitar por WhatsApp (ADR-067, revisión
del 15 dic 2026).

| Caso | Situación                                          | Resultado                              |
|------|----------------------------------------------------|----------------------------------------|
| G1   | Crearla con el id de la web; reintentarlo          | La misma: `created` y luego no; otro   |
|      |                                                    | creador con ese id, QuickMatchIdTaken  |
| G2   | La del asistente (marcada al crearla o al preparar | No sale en «Mis partidas» de nadie     |
|      | un sitio), sin empezar; y ya empezada              | hasta empezar; empezada, sí            |
| G3   | Confirmar un sitio con equipo en una sin equipos   | InvalidTeamAssignmentViolation         |
| G4   | Preparar un sitio con el id de una cuenta          | DuplicateParticipantViolation          |
"""

from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.dto.quick_match_dto import (
    CreateQuickMatchRequestDTO,
    PrepareSlotRequestDTO,
)
from src.modules.quick_match.application.exceptions import QuickMatchIdTakenError
from src.modules.quick_match.application.use_cases.create_quick_match_use_case import (
    CreateQuickMatchUseCase,
)
from src.modules.quick_match.application.use_cases.list_my_quick_matches_use_case import (
    ListMyQuickMatchesUseCase,
)
from src.modules.quick_match.application.use_cases.prepare_slot_use_case import (
    PrepareSlotUseCase,
)
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    DuplicateParticipantViolation,
    InvalidTeamAssignmentViolation,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from tests.unit.modules.quick_match.conftest import create_golf_course, create_user

pytestmark = pytest.mark.asyncio


def _crea(qm_uow, golf_course_uow, user_uow, quien, campo, **mas):
    return CreateQuickMatchUseCase(qm_uow, golf_course_uow, user_uow).execute_idempotente(
        CreateQuickMatchRequestDTO(
            creator_id=quien.id.value,
            golf_course_id=campo.id.value,
            scoring_format="STABLEFORD",
            **mas,
        )
    )


async def test_create_with_web_id_retry_same_match(qm_uow, golf_course_uow, user_uow):
    """
    G1. Given el id que genera la web
    When: Ana crea la partida con él, lo reintenta, y Bea lo usa
    Then: la primera, `created`; el reintento, la misma sin crear otra; Bea, QuickMatchIdTaken
    """
    ana = await create_user(user_uow, "g1a@test.com")
    bea = await create_user(user_uow, "g1b@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    web = uuid4()

    primera = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, quick_match_id=web)
    otra_vez = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, quick_match_id=web)
    with pytest.raises(QuickMatchIdTakenError):
        await _crea(qm_uow, golf_course_uow, user_uow, bea, campo, quick_match_id=web)

    assert (primera.created, primera.quick_match.id) == (True, web)
    assert (otra_vez.created, otra_vez.quick_match.id) == (False, web)
    async with qm_uow:
        assert len(await qm_uow.quick_matches.list_open()) == 1


@pytest.mark.parametrize("como", ["al_crearla", "al_preparar"])
async def test_list_mine_wizard_pending_hidden_until_started(
    qm_uow, golf_course_uow, user_uow, como
):
    """
    G2. Given una partida de Ana sin empezar del asistente (marcada al crearla, o al preparar
        su primer sitio) y otra sin empezar de otra vía
    When: Ana mira «Mis partidas», antes y después de empezar la del asistente
    Then: antes solo sale la otra; empezada, las dos
    """
    ana = await create_user(user_uow, f"g2{como}@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    asistente = await _crea(
        qm_uow, golf_course_uow, user_uow, ana, campo, from_wizard=como == "al_crearla"
    )
    if como == "al_preparar":
        await PrepareSlotUseCase(qm_uow, user_uow).execute(
            PrepareSlotRequestDTO(
                quick_match_id=asistente.quick_match.id,
                requester_id=ana.id.value,
                participant_id=uuid4(),
            )
        )
    otra = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo)
    listar = ListMyQuickMatchesUseCase(qm_uow, user_uow)

    antes = await listar.execute(str(ana.id.value))
    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(QuickMatchId(asistente.quick_match.id))
        for p in [p for p in guardada.participants if p.prepared]:
            guardada.confirm_slot(p.participant_id, "Juan", None, TeeColor.WHITE, None)
        guardada.start([guardada.creator_participant_id])
        await qm_uow.quick_matches.update(guardada)
    despues = await listar.execute(str(ana.id.value))

    assert [q.id for q in antes.quick_matches] == [otra.quick_match.id]
    assert antes.total_count == 1
    assert {q.id for q in despues.quick_matches} == {
        otra.quick_match.id,
        asistente.quick_match.id,
    }


async def test_confirm_slot_team_in_format_without_teams_raises(qm_uow, golf_course_uow, user_uow):
    """
    G3. Given un sitio preparado en una partida sin equipos (Stableford)
    When: se confirma con equipo
    Then: InvalidTeamAssignmentViolation, como al añadir a alguien
    """
    ana = await create_user(user_uow, "g3@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    creada = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo)
    async with qm_uow:
        partida = await qm_uow.quick_matches.find_by_id(QuickMatchId(creada.quick_match.id))
    sitio = ParticipantId(uuid4())
    partida.prepare_slot(sitio)

    with pytest.raises(InvalidTeamAssignmentViolation):
        partida.confirm_slot(sitio, "Juan", None, TeeColor.WHITE, None, team="A")


async def test_prepare_slot_with_account_id_raises(qm_uow, golf_course_uow, user_uow):
    """
    G4. Given la partida de Ana y la cuenta de Bea
    When: se prepara un sitio con el id de la cuenta de Bea
    Then: DuplicateParticipantViolation (409): ese id es el de su participante si entra
    """
    ana = await create_user(user_uow, "g4a@test.com")
    bea = await create_user(user_uow, "g4b@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    creada = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo)

    with pytest.raises(DuplicateParticipantViolation):
        await PrepareSlotUseCase(qm_uow, user_uow).execute(
            PrepareSlotRequestDTO(
                quick_match_id=creada.quick_match.id,
                requester_id=ana.id.value,
                participant_id=bea.id.value,
            )
        )
