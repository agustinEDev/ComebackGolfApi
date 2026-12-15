"""
«Cancelar» el asistente borra la partida sin empezar con sus sitios y enlaces (ADR-067, 15 dic
2026).

| Caso | Situación                                          | Resultado                              |
|------|----------------------------------------------------|----------------------------------------|
| D1   | El creador la borra, con un hueco libre y otro     | Borrada; antes de bloquearla, los      |
|      | ocupado por Juan                                   | enlaces de los dos huecos; después,    |
|      |                                                    | anulados; su Actividad, olvidada (de   |
|      |                                                    | Ana y Juan); el número de los dos. A   |
|      |                                                    | Juan, sin aviso: no hay uno de         |
|      |                                                    | «partida cancelada». Y el aviso a Ana  |
|      |                                                    | de que Juan ocupó su hueco, borrado    |
| D4   | Entre leerla y bloquearla se prepara otro sitio    | Se deshace y se vuelve a empezar: su   |
|      |                                                    | enlace se bloquea ANTES que la partida |
|      |                                                    | y se anula                             |
| D2   | Otro / ya empezada / no existe / otra pendiente    | 403 / 409 / 404 / 409 NOT_FROM_WIZARD, |
|      | (no del asistente)                                 | sin tocar nada                         |
| D3   | La empiezan entre leerla y bloquearla              | 409 y sigue, sin anular enlaces        |
"""

from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.dto.quick_match_dto import (
    DeletePendingQuickMatchRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    NotQuickMatchCreatorError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.use_cases.delete_pending_quick_match_use_case import (
    DeletePendingQuickMatchUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    InvalidQuickMatchStatusViolation,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.scoring_format import ScoringFormat
from tests.unit.modules.quick_match.conftest import create_golf_course, create_user

pytestmark = pytest.mark.asyncio


class _Enlaces:
    def __init__(self):
        self.orden: list = []

    async def bloquea_el_del_hueco(self, quick_match_id, participant_id):
        self.orden.append(("bloquea", participant_id))

    async def anula_el_del_hueco(self, quick_match_id, participant_id):
        self.orden.append(("anula", participant_id))


class _Actividad:
    def __init__(self):
        self.olvidadas: list = []
        self.avisos_olvidados: list = []

    async def forget(self, quick_match_id, player_ids):
        self.olvidadas.append((quick_match_id, set(player_ids)))

    async def forget_slot_claims(self, quick_match_id):
        self.avisos_olvidados.append(quick_match_id)
        return 1

    async def hand_over_new_course(self, golf_course_id, player_ids):
        return None

    async def withdraw_player(self, quick_match_id, player):
        return False


class _Buzon:
    def __init__(self):
        self.avisos: list = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)


async def _escena(qm_uow, golf_course_uow, user_uow, correo):
    ana = await create_user(user_uow, correo)
    campo = await create_golf_course(golf_course_uow, ana.id)
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=ana.id,
        golf_course_id=campo.id,
        scoring_format=ScoringFormat.STABLEFORD,
        from_wizard=True,
    )
    libre = QuickMatchParticipant.for_guest(
        "Luis", None, tee_color=TeeColor.WHITE, tee_gender=Gender.MALE, reserved_for_link=True
    )
    ocupado = QuickMatchParticipant.for_guest(
        "Juan", None, tee_color=TeeColor.WHITE, tee_gender=Gender.MALE, reserved_for_link=True
    )
    partida.add_participant(libre)
    partida.add_participant(ocupado)
    juan = UserId(uuid4())
    partida.claim_slot(ocupado.participant_id, juan, uuid4(), ahora_utc_sin_zona())
    async with qm_uow:
        await qm_uow.quick_matches.add(partida)
    return ana, partida, libre, ocupado, juan


def _borra(qm_uow, partida, quien, enlaces=None, buzon=None, actividad=None):
    return DeletePendingQuickMatchUseCase(
        qm_uow, enlaces or _Enlaces(), actividad or _Actividad(), buzon or _Buzon()
    ).execute(
        DeletePendingQuickMatchRequestDTO(quick_match_id=partida.id.value, requester_id=quien.value)
    )


async def _sigue(qm_uow, partida):
    async with qm_uow:
        return await qm_uow.quick_matches.find_by_id(partida.id)


async def test_delete_pending_by_creator_deleted_and_links_revoked(
    qm_uow, golf_course_uow, user_uow
):
    """
    D1. Given la partida sin empezar de Ana, con un hueco libre y otro ocupado por Juan
    When: Ana la borra
    Then: ya no está; antes de bloquearla se bloquean los enlaces de los dos huecos, y después
          se anulan; se olvida su Actividad (de Ana y de Juan); se encola el número de los dos
    """
    ana, partida, libre, ocupado, juan = await _escena(
        qm_uow, golf_course_uow, user_uow, "d1@test.com"
    )
    enlaces, buzon, actividad = _Enlaces(), _Buzon(), _Actividad()

    await _borra(qm_uow, partida, ana.id, enlaces, buzon, actividad)

    huecos = [libre.participant_id.value, ocupado.participant_id.value]
    assert await _sigue(qm_uow, partida) is None
    assert enlaces.orden == [
        *(("bloquea", h) for h in huecos),
        *(("anula", h) for h in huecos),
    ]
    assert {a.user_id for a in buzon.avisos} == {ana.id, juan}
    assert actividad.olvidadas == [(str(partida.id.value), {ana.id, juan})]
    # Y los avisos a Ana de quien ocupó un hueco (siga o no): abrirían una que no existe
    assert actividad.avisos_olvidados == [str(partida.id.value)]


@pytest.mark.parametrize("caso", ["otro", "empezada", "no_existe", "no_asistente"])
async def test_delete_pending_not_allowed_raises(qm_uow, golf_course_uow, user_uow, caso):
    """
    D2. Given la partida de Ana
    When: la borra otro, ya empezada, una que no existe, u otra pendiente (no del asistente)
    Then: NotQuickMatchCreatorError / InvalidQuickMatchStatusViolation /
          QuickMatchNotFoundError / NotFromWizardError, sin tocar nada
    """
    ana, partida, *_ = await _escena(qm_uow, golf_course_uow, user_uow, f"d2{caso}@test.com")
    quien, error = ana.id, InvalidQuickMatchStatusViolation
    if caso == "otro":
        quien, error = UserId(uuid4()), NotQuickMatchCreatorError
    elif caso == "empezada":
        partida.start([partida.creator_participant_id])
        async with qm_uow:
            await qm_uow.quick_matches.update(partida)
    elif caso == "no_asistente":
        from src.modules.quick_match.application.exceptions import NotFromWizardError

        partida._from_wizard = False
        async with qm_uow:
            await qm_uow.quick_matches.update(partida)
        error = NotFromWizardError
    enlaces = _Enlaces()
    objetivo = partida
    if caso == "no_existe":
        objetivo, error = (
            QuickMatch.create(
                id=QuickMatchId.generate(),
                creator_id=ana.id,
                golf_course_id=partida.golf_course_id,
                scoring_format=ScoringFormat.STABLEFORD,
            ),
            QuickMatchNotFoundError,
        )

    with pytest.raises(error):
        await _borra(qm_uow, objetivo, quien, enlaces)

    assert await _sigue(qm_uow, partida) is not None
    assert enlaces.orden == []


async def test_delete_pending_started_meanwhile_raises_and_keeps(qm_uow, golf_course_uow, user_uow):
    """
    D3. Given la partida sin empezar de Ana
    When: Ana la borra y, entre leerla y bloquearla, la empiezan (otra pestaña)
    Then: InvalidQuickMatchStatusViolation; sigue, y no se anula ningún enlace
    """
    ana, partida, *_ = await _escena(qm_uow, golf_course_uow, user_uow, "d3@test.com")
    original = qm_uow.quick_matches.find_by_id_for_update

    async def empezada(quick_match_id):
        actual = await original(quick_match_id)
        actual.start([actual.creator_participant_id])
        return actual

    qm_uow.quick_matches.find_by_id_for_update = empezada
    enlaces = _Enlaces()

    with pytest.raises(InvalidQuickMatchStatusViolation):
        await _borra(qm_uow, partida, ana.id, enlaces)

    assert await _sigue(qm_uow, partida) is not None
    assert all(paso == "bloquea" for paso, _ in enlaces.orden)


async def test_delete_pending_slot_prepared_meanwhile_retries_locking_it_first(
    qm_uow, golf_course_uow, user_uow
):
    """
    D4. Given la partida sin empezar de Ana
    When: la borra y, entre leerla y bloquearla, se prepara otro sitio
    Then: no bloquea su enlace con la partida ya cogida: vuelve a empezar, lo bloquea antes
          que la partida, y lo anula
    """
    from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId

    ana, partida, libre, _, _ = await _escena(qm_uow, golf_course_uow, user_uow, "d4@test.com")
    nuevo = ParticipantId(uuid4())
    original = qm_uow.quick_matches.find_by_id_for_update
    enlaces = _Enlaces()

    async def con_otro_sitio_la_primera_vez(quick_match_id):
        actual = await original(quick_match_id)
        enlaces.orden.append(("partida", None))
        if not actual.is_participant(nuevo):
            actual.remove_participant(libre.participant_id, by_creator=True)
            actual.prepare_slot(nuevo)
        return actual

    qm_uow.quick_matches.find_by_id_for_update = con_otro_sitio_la_primera_vez

    await _borra(qm_uow, partida, ana.id, enlaces)

    orden = enlaces.orden
    segunda = [i for i, paso in enumerate(orden) if paso == ("partida", None)][1]
    assert orden.index(("bloquea", nuevo.value)) < segunda
    assert ("anula", nuevo.value) in orden[segunda:]
