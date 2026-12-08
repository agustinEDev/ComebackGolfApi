"""
El número del icono cuando cambia la estructura o el estado de la competición (ADR-063, la
PR que sigue a la #131).

Las sesiones sin partidos (organizador), los sobres por entregar (capitanes) y los partidos
en juego (jugadores) cambian sin que nadie anote nada. El BADGE va en la misma transacción,
una sola vez, sin actor.

    #   el cambio                                   | BADGE a
    ----|-------------------------------------------|-----------------------------------------
    E1  formar los equipos                          | organizador y capitanes
    E2  deshacerlos                                 | organizador y capitanes
    E3  la agenda automática                        | organizador y capitanes
    E4  la agenda manual (no crea nada)             | nadie
    E5  cubrir el puesto de un capitán              | organizador y capitanes (el nuevo)
    E6  terminar el torneo                          | organizador, capitanes e inscritos
    E7  volver de en juego a cerrada                | organizador, capitanes e inscritos
    E8  volver de terminada a en juego              | organizador, capitanes e inscritos
    E9  quien no organiza lo intenta                | nadie
    E10 volver a cerrar una en juego (cerrar inscr.)  | organizador, capitanes e inscritos
    E11 cancelar una en juego o cerrada, sin invitar  | organizador, capitanes e inscritos
    E12 aprobar a alguien deshace los equipos         | organizador y capitanes (sus sobres)
    E13 aceptar una invitación deshace los equipos    | el invitado, organizador y capitanes
    E14 cancelar con un jugador en un partido que ya | también él (su partido deja de contar)
        no está inscrito
"""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.competition_dto import (
    CancelCompetitionRequestDTO,
    CloseEnrollmentsRequestDTO,
    CompleteCompetitionRequestDTO,
    FillCaptainRequestDTO,
    RevertCompetitionStatusRequestDTO,
    RevertCompetitionToInProgressRequestDTO,
)
from src.modules.competition.application.dto.enrollment_dto import HandleEnrollmentRequestDTO
from src.modules.competition.application.dto.invitation_dto import RespondInvitationRequestDTO
from src.modules.competition.application.dto.round_match_dto import (
    AssignTeamsRequestDTO,
    ConfigureScheduleRequestDTO,
)
from src.modules.competition.application.exceptions import NotCompetitionCreatorError
from src.modules.competition.application.use_cases.assign_teams_use_case import (
    AssignTeamsUseCase,
)
from src.modules.competition.application.use_cases.cancel_competition_use_case import (
    CancelCompetitionUseCase,
)
from src.modules.competition.application.use_cases.close_enrollments_use_case import (
    CloseEnrollmentsUseCase,
)
from src.modules.competition.application.use_cases.complete_competition_use_case import (
    CompleteCompetitionUseCase,
)
from src.modules.competition.application.use_cases.configure_schedule_use_case import (
    ConfigureScheduleUseCase,
)
from src.modules.competition.application.use_cases.fill_captain_use_case import (
    FillCaptainUseCase,
)
from src.modules.competition.application.use_cases.handle_enrollment_use_case import (
    HandleEnrollmentUseCase,
)
from src.modules.competition.application.use_cases.respond_to_invitation_use_case import (
    RespondToInvitationUseCase,
)
from src.modules.competition.application.use_cases.revert_competition_status_use_case import (
    RevertCompetitionStatusUseCase,
)
from src.modules.competition.application.use_cases.revert_competition_to_in_progress_use_case import (
    RevertCompetitionToInProgressUseCase,
)
from src.modules.competition.application.use_cases.undo_teams_use_case import UndoTeamsUseCase
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.user.domain.value_objects.user_id import UserId
from tests.unit.modules.competition.application.use_cases import (
    test_configure_schedule_use_case as agenda,
    test_equipos_formados_congelados as congelados,
)
from tests.unit.modules.competition.application.use_cases.helpers import USUARIOS_CON_GENERO
from tests.unit.modules.competition.application.use_cases.test_captaincy_after_draft import (
    Torneo,
)
from tests.unit.modules.competition.application.use_cases.test_deshacer_equipos import (
    _jugador,
    _montar,
)
from tests.unit.modules.competition.application.use_cases.test_numero_de_los_invitados import (
    Buzon,
)

pytestmark = pytest.mark.asyncio


async def _mueve(uow, comp_id, *pasos: str) -> None:
    """Lleva la competición por esas transiciones de la entidad."""
    async with uow:
        competicion = await uow.competitions.find_by_id(comp_id)
        for paso in pasos:
            getattr(competicion, paso)()
        await uow.competitions.update(competicion)
        await uow.commit()


async def test_e1_formar_los_equipos():
    """Given capitanas y sin equipos / When se forman / Then organizador y capitanas."""
    t = await Torneo().montar(repartir=False)
    buzon = Buzon(t.uow)
    usuarios = AsyncMock()
    usuarios.find_by_id = AsyncMock(return_value=None)

    await AssignTeamsUseCase(t.uow, usuarios, buzon=buzon).execute(
        AssignTeamsRequestDTO(competition_id=t.comp_id.value, mode="AUTOMATIC"), t.organizador
    )

    assert buzon.una_dentro == {t.organizador, t.ana, t.bea}


async def test_e2_deshacer_los_equipos():
    """Given equipos sin partidos / When se deshacen / Then organizador y capitanes."""
    uow, comp_id, _, equipo_a, equipo_b = await _montar()
    buzon = Buzon(uow)

    await UndoTeamsUseCase(uow, buzon=buzon).execute(comp_id.value, equipo_a[0])

    # El organizador es el capitán del A
    assert buzon.una_dentro == {equipo_a[0], equipo_b[0]}


async def _agenda(modo: str):
    uow, organizador = InMemoryUnitOfWork(), UserId(uuid4())
    competicion = (
        await agenda.TestConfigureScheduleUseCase()._create_closed_competition_with_course(
            uow, organizador, GolfCourseId(uuid4())
        )
    )
    buzon = Buzon(uow)
    await ConfigureScheduleUseCase(uow=uow, buzon=buzon).execute(
        ConfigureScheduleRequestDTO(
            competition_id=str(competicion.id.value), mode=modo, total_sessions=2
        ),
        organizador,
    )
    return buzon, organizador


async def test_e3_la_agenda_automatica():
    """Given una cerrada con campo / When se genera la agenda / Then el organizador."""
    buzon, organizador = await _agenda("AUTOMATIC")

    assert buzon.una_dentro == {organizador}


async def test_e4_la_agenda_manual_no_avisa():
    """Given una cerrada / When se pide la agenda manual (no crea nada) / Then nadie."""
    buzon, _ = await _agenda("MANUAL")

    assert buzon.llamadas == []


async def test_e5_cubrir_el_puesto_de_capitan():
    """Given Ana se fue sin subcapitán / When se cubre / Then el nuevo, Bea y el organizador."""
    t = await (await Torneo().montar()).con_partidos()
    await t.baja_de_antes(t.ana)
    nuevo = t.de_a()
    buzon = Buzon(t.uow)

    await FillCaptainUseCase(t.uow, t.usuarios, buzon=buzon).execute(
        FillCaptainRequestDTO(competition_id=t.comp_id.value, team="A", player_id=nuevo.value),
        t.organizador,
    )

    assert buzon.una_dentro == {nuevo, t.bea, t.organizador}


async def test_e6_terminar_el_torneo():
    """Given en juego sin nada pendiente / When se termina / Then organizador, capitanes e inscritos."""
    uow, comp_id, _, equipo_a, equipo_b = await _montar()
    await _mueve(uow, comp_id, "start")
    buzon = Buzon(uow)

    await CompleteCompetitionUseCase(uow, buzon=buzon).execute(
        CompleteCompetitionRequestDTO(competition_id=comp_id.value), equipo_a[0]
    )

    assert buzon.una_dentro == {*equipo_a, *equipo_b}


async def test_e7_volver_a_cerrada():
    """Given en juego / When vuelve a cerrada / Then organizador, capitanes e inscritos."""
    uow, comp_id, _, equipo_a, equipo_b = await _montar()
    await _mueve(uow, comp_id, "start")
    buzon = Buzon(uow)

    await RevertCompetitionStatusUseCase(uow, buzon=buzon).execute(
        RevertCompetitionStatusRequestDTO(competition_id=comp_id.value), equipo_a[0]
    )

    assert buzon.una_dentro == {*equipo_a, *equipo_b}


async def test_e8_volver_a_en_juego():
    """Given terminada / When vuelve a en juego / Then organizador, capitanes e inscritos."""
    uow, comp_id, _, equipo_a, equipo_b = await _montar()
    await _mueve(uow, comp_id, "start", "complete")
    buzon = Buzon(uow)

    await RevertCompetitionToInProgressUseCase(uow, buzon=buzon).execute(
        RevertCompetitionToInProgressRequestDTO(competition_id=comp_id.value), equipo_a[0]
    )

    assert buzon.una_dentro == {*equipo_a, *equipo_b}


async def test_e9_quien_no_organiza_no_avisa_a_nadie():
    """Given en juego / When otro intenta volver a cerrada / Then error y ni un aviso."""
    uow, comp_id, *_ = await _montar()
    await _mueve(uow, comp_id, "start")
    buzon = Buzon(uow)

    with pytest.raises(NotCompetitionCreatorError):
        await RevertCompetitionStatusUseCase(uow, buzon=buzon).execute(
            RevertCompetitionStatusRequestDTO(competition_id=comp_id.value), UserId(uuid4())
        )

    assert buzon.llamadas == []


async def test_e10_cerrar_una_en_juego_avisa_a_todos():
    """
    Given en juego
    When se cierra la inscripción (vuelve a cerrada)
    Then organizador, capitanes e inscritos: sus hándicaps sin actualizar vuelven a contar
    """
    uow, comp_id, _, equipo_a, equipo_b = await _montar()
    await _mueve(uow, comp_id, "start")
    buzon = Buzon(uow)

    await CloseEnrollmentsUseCase(uow, USUARIOS_CON_GENERO, buzon=buzon).execute(
        CloseEnrollmentsRequestDTO(competition_id=comp_id.value), equipo_a[0]
    )

    assert buzon.una_dentro == {*equipo_a, *equipo_b}


@pytest.mark.parametrize("pasos", [("start",), ()], ids=["en-juego", "cerrada"])
async def test_e11_cancelar_sin_invitaciones(pasos):
    """Given en juego o cerrada, sin invitaciones / When se cancela / Then todos los de dentro."""
    uow, comp_id, _, equipo_a, equipo_b = await _montar()
    await _mueve(uow, comp_id, *pasos)
    buzon = Buzon(uow)

    await CancelCompetitionUseCase(uow, usuarios=USUARIOS_CON_GENERO, buzon=buzon).execute(
        CancelCompetitionRequestDTO(competition_id=comp_id.value), equipo_a[0]
    )

    assert buzon.una_dentro == {*equipo_a, *equipo_b}


async def _solicitud(uow, comp_id) -> Enrollment:
    solicitud = Enrollment.request(
        id=EnrollmentId.generate(), competition_id=comp_id, user_id=UserId(uuid4())
    )
    async with uow:
        await uow.enrollments.add(solicitud)
        await uow.commit()
    return solicitud


async def test_e12_aprobar_deshace_los_equipos_y_avisa_a_los_capitanes():
    """Given equipos sin partidos, reabierta / When se aprueba una solicitud / Then capitanes."""
    uow, comp_id, _, equipo_a, equipo_b = await congelados._reabierta()
    solicitud = await _solicitud(uow, comp_id)
    buzon = Buzon(uow)

    await HandleEnrollmentUseCase(uow, USUARIOS_CON_GENERO, buzon=buzon).execute(
        HandleEnrollmentRequestDTO(enrollment_id=solicitud.id.value, action="APPROVE"),
        equipo_a[0],
    )

    assert buzon.una_dentro == {equipo_a[0], equipo_b[0]}


async def test_e13_aceptar_deshace_los_equipos_y_avisa_a_los_capitanes():
    """Given equipos sin partidos, reabierta / When se acepta una invitación / Then capitanes."""
    uow, comp_id, _, equipo_a, equipo_b = await congelados._reabierta()
    usuarios, invitado, invitacion = await congelados.TestJ4Invitacion()._invitado(uow, comp_id)
    buzon = Buzon(uow)

    await RespondToInvitationUseCase(uow, usuarios, buzon=buzon).execute(
        RespondInvitationRequestDTO(
            invitation_id=invitacion.id.value, user_id=invitado.id.value, action="ACCEPT"
        )
    )

    assert buzon.una_dentro == {invitado.id, equipo_a[0], equipo_b[0]}


async def test_e14_cancelar_avisa_a_quien_juega_un_partido_sin_estar_inscrito():
    """
    Given un partido de la sesión con un jugador que ya no está inscrito (se retiró en
          pleno torneo y su partido siguió)
    When se cancela
    Then también él: su partido deja de contar
    """
    uow, comp_id, round_id, equipo_a, equipo_b = await _montar()
    fuera = UserId(uuid4())
    async with uow:
        await uow.matches.add(
            Match.create(
                round_id=round_id,
                match_number=1,
                team_a_players=[_jugador(fuera)],
                team_b_players=[_jugador(equipo_b[1])],
            )
        )
        await uow.commit()
    buzon = Buzon(uow)

    await CancelCompetitionUseCase(uow, usuarios=USUARIOS_CON_GENERO, buzon=buzon).execute(
        CancelCompetitionRequestDTO(competition_id=comp_id.value), equipo_a[0]
    )

    assert fuera in buzon.una_dentro
