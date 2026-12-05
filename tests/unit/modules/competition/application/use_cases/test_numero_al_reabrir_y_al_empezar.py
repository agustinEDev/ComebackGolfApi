"""
El número del icono al reabrir la inscripción y al empezar la competición (ADR-063,
decisión del dueño del 5 dic 2026).

Reabrir devuelve a pendientes las invitaciones que esperaban, vuelve a contar las
solicitudes del organizador, borra las partidas que no salieron y retira los hándicaps sin
actualizar. Empezar deja de contar los hándicaps sin actualizar (solo cuentan cerrada). El
BADGE va en la misma transacción, una sola vez, sin actor.

    #   el cambio                                       | BADGE a
    ----|-----------------------------------------------|-------------------------------------
    A1  reabrir a mano, con una invitación por correo  | el invitado, organizador, inscritos
        esperando
    A2  se reabre sola al mover el torneo (R3)          | el invitado y el organizador
    A3  editarla, o moverla con el plazo ya pasado      | nadie (no se reabre)
    A4  iniciarla a mano                                | organizador, capitanes, inscritos
    A5  la arranca el primer golpe de un partido        | los del partido y el organizador
    A6  la arranca el primer hoyo de una partida        | los de la partida y el organizador
    A7  la arranca el organizador corrigiendo un hoyo   | los de la partida y el organizador
    A8  iniciarla con un capitán ya sin inscripción     | también ese capitán (sus sobres)
    A9  cancelarla con un retirado en una partida que  | también él (su partida deja de contar)
        ya salió
    A10 reabrirla con ese retirado                      | también él
    A11 volver a cerrarla (desde abierta)               | él y los inscritos (vuelve a contar)
"""

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.competition.application.dto.competition_dto import (
    CancelCompetitionRequestDTO,
    CloseEnrollmentsRequestDTO,
    ReopenEnrollmentsRequestDTO,
    StartCompetitionRequestDTO,
    UpdateCompetitionRequestDTO,
)
from src.modules.competition.application.dto.partidas_dto import CorrectHoleBodyDTO
from src.modules.competition.application.dto.scoring_dto import SubmitHoleScoreBodyDTO
from src.modules.competition.application.use_cases.anotar_hoyo_de_partida_use_case import (
    AnotarHoyoDePartidaUseCase,
)
from src.modules.competition.application.use_cases.cancel_competition_use_case import (
    CancelCompetitionUseCase,
)
from src.modules.competition.application.use_cases.close_enrollments_use_case import (
    CloseEnrollmentsUseCase,
)
from src.modules.competition.application.use_cases.organizador_de_partidas_use_case import (
    CorregirHoyoDePartidaUseCase,
)
from src.modules.competition.application.use_cases.reopen_enrollments_use_case import (
    ReopenEnrollmentsUseCase,
)
from src.modules.competition.application.use_cases.start_competition_use_case import (
    StartCompetitionUseCase,
)
from src.modules.competition.application.use_cases.submit_hole_score_use_case import (
    SubmitHoleScoreUseCase,
)
from src.modules.competition.application.use_cases.update_competition_use_case import (
    UpdateCompetitionUseCase,
)
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.services.location_builder import LocationBuilder
from src.modules.competition.domain.services.scoring_service import ScoringService
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as UsuariosEnMemoria,
)
from tests.unit.modules.competition.application.use_cases import (
    test_plazo_respuestas_del_15_nov as r3,
    test_submit_hole_score_auto_open as ryder,
)
from tests.unit.modules.competition.application.use_cases.helpers import USUARIOS_CON_GENERO
from tests.unit.modules.competition.application.use_cases.test_anotar_hoyo_de_partida_use_case import (
    _partida,
)
from tests.unit.modules.competition.application.use_cases.test_deshacer_equipos import _montar
from tests.unit.modules.competition.application.use_cases.test_numero_de_los_invitados import (
    Buzon,
    _cuenta,
    _escena,
)

pytestmark = pytest.mark.asyncio


async def test_a1_reabrir_a_mano():
    """
    Given cerrada con una invitación por correo esperando
    When el organizador reabre
    Then BADGE al invitado (vuelve a contar), al organizador y a los inscritos
    """
    e = await _escena()
    await CloseEnrollmentsUseCase(e.uow, e.usuarios.users).execute(
        CloseEnrollmentsRequestDTO(competition_id=e.comp_id.value), e.organizador
    )
    buzon = Buzon(e.uow)

    await ReopenEnrollmentsUseCase(e.uow, usuarios=e.usuarios.users, buzon=buzon).execute(
        ReopenEnrollmentsRequestDTO(competition_id=e.comp_id.value), e.organizador
    )

    assert buzon.una_dentro == {e.invitada.id, e.organizador, e.otro}


async def _cerrada_por_el_plazo_con_invitada():
    uow, usuarios = InMemoryUnitOfWork(), UsuariosEnMemoria()
    competition = await r3._cerrada(uow, por_el_plazo=True)
    invitada = await _cuenta(usuarios, verificada=True)
    invitacion = Invitation.create(
        id=InvitationId.generate(),
        competition_id=competition.id,
        inviter_id=competition.creator_id,
        invitee_email=str(invitada.email),
        invitee_user_id=None,
    )
    invitacion.put_on_hold()
    async with uow:
        await uow.invitations.add(invitacion)
    return uow, usuarios, competition, invitada


def _mover(uow, usuarios, buzon, ahora):
    return UpdateCompetitionUseCase(
        uow,
        LocationBuilder(uow.countries),
        r3._Campos(),
        plazo=r3._plazo(ahora),
        usuarios=usuarios.users,
        buzon=buzon,
    )


async def test_a2_se_reabre_sola_al_mover_el_torneo():
    """Given cerrada por el plazo / When se mueve y se reabre (R3) / Then invitado y organizador."""
    uow, usuarios, competition, invitada = await _cerrada_por_el_plazo_con_invitada()
    buzon = Buzon(uow)

    await _mover(uow, usuarios, buzon, r3.DESPUES).execute(
        competition.id, r3._fechas(7), competition.creator_id
    )

    assert {invitada.id, competition.creator_id} <= buzon.una_dentro


async def test_a3_editar_sin_reabrir_no_avisa():
    """Given abierta / When el organizador le cambia el nombre / Then nadie (nada se reabre)."""
    e = await _escena()
    buzon = Buzon(e.uow)

    await UpdateCompetitionUseCase(
        e.uow,
        LocationBuilder(e.uow.countries),
        r3._Campos(),
        usuarios=e.usuarios.users,
        buzon=buzon,
    ).execute(e.comp_id, UpdateCompetitionRequestDTO(name="Otra Copa"), e.organizador)

    assert buzon.llamadas == []


async def test_a3_moverla_con_el_plazo_ya_pasado_no_avisa():
    """Given cerrada por el plazo / When se mueve y su plazo nuevo ya pasó / Then nadie."""
    uow, usuarios, competition, _ = await _cerrada_por_el_plazo_con_invitada()
    buzon = Buzon(uow)

    await _mover(uow, usuarios, buzon, r3.DESPUES + timedelta(days=30)).execute(
        competition.id, r3._fechas(7), competition.creator_id
    )

    assert buzon.llamadas == []


async def test_a4_iniciarla_a_mano():
    """Given cerrada con equipos / When se inicia / Then organizador, capitanes e inscritos."""
    uow, comp_id, _, equipo_a, equipo_b = await _montar()
    buzon = Buzon(uow)

    await StartCompetitionUseCase(uow, buzon=buzon).execute(
        StartCompetitionRequestDTO(competition_id=comp_id.value), equipo_a[0]
    )

    assert buzon.una_dentro == {*equipo_a, *equipo_b}


async def test_a5_la_arranca_el_primer_golpe_de_un_partido():
    """Given cerrada y ya es la hora / When el primer golpe / Then el partido y el organizador."""
    uow = InMemoryUnitOfWork()
    competicion, _r, match, a, b = await ryder._monta(uow, competicion_en_curso=False)
    buzon = Buzon(uow)
    usuarios = AsyncMock()
    usuarios.find_by_id = AsyncMock(
        return_value=MagicMock(display_name_or_legal=MagicMock(return_value="Jugador"))
    )
    caso = SubmitHoleScoreUseCase(
        uow,
        usuarios,
        ScoringService(),
        ryder._ReposDeCampos(),
        now=lambda: ryder.DESPUES,
        buzon=buzon,
    )

    await caso.execute(str(match.id), 1, ryder._body(b), a.user_id)

    assert buzon.una_dentro == {a.user_id, b.user_id, competicion.creator_id}


async def test_a6_la_arranca_el_primer_hoyo_de_una_partida():
    """Given cerrada y la franja abierta / When el primer hoyo / Then la partida y el organizador."""
    escenario, partida = await _partida()
    a = partida.user_ids[0]
    buzon = Buzon(escenario.uow)

    await AnotarHoyoDePartidaUseCase(
        uow=escenario.uow, zonas=escenario.zonas, reloj=lambda: escenario.ahora, buzon=buzon
    ).execute(
        partida.id.value,
        1,
        SubmitHoleScoreBodyDTO(own_score=4, marked_player_id=str(partida.marcadores[a].value)),
        a,
    )

    assert {*partida.user_ids, escenario.creador} <= buzon.una_dentro


async def test_a7_la_arranca_el_organizador_corrigiendo_un_hoyo():
    """Given cerrada / When el organizador corrige el primer hoyo / Then la partida y él."""
    escenario, partida = await _partida()
    buzon = Buzon(escenario.uow)

    await CorregirHoyoDePartidaUseCase(
        uow=escenario.uow, zonas=escenario.zonas, reloj=lambda: escenario.ahora, buzon=buzon
    ).execute(
        partida.id.value,
        partida.user_ids[0].value,
        1,
        CorrectHoleBodyDTO(own_score=4),
        escenario.creador,
        False,
    )

    assert {*partida.user_ids, escenario.creador} <= buzon.una_dentro


async def test_a8_iniciarla_avisa_a_los_capitanes_aunque_no_esten_inscritos():
    """Given el capitán B se retiró (baja de antes) / When se inicia / Then también él."""
    uow, comp_id, _, equipo_a, equipo_b = await _montar()
    async with uow:
        inscripcion = await uow.enrollments.find_by_user_and_competition(equipo_b[0], comp_id)
        inscripcion.withdraw()
        await uow.enrollments.update(inscripcion)
        await uow.commit()
    buzon = Buzon(uow)

    await StartCompetitionUseCase(uow, buzon=buzon).execute(
        StartCompetitionRequestDTO(competition_id=comp_id.value), equipo_a[0]
    )

    assert equipo_b[0] in buzon.una_dentro


async def _con_un_retirado_que_ya_salio():
    """Una franja con su partida ya en juego y uno de sus jugadores retirado del torneo."""
    escenario, partida = await _partida()
    retirado = partida.user_ids[0]
    async with escenario.uow:
        salida = await escenario.uow.partidas.find_by_id(partida.id)
        salida.empezar()
        await escenario.uow.partidas.guardar([salida])
        inscripcion = await escenario.uow.enrollments.find_by_user_and_competition(
            retirado, escenario.competicion.id
        )
        inscripcion.withdraw()
        await escenario.uow.enrollments.update(inscripcion)
        await escenario.uow.commit()
    return escenario, partida, retirado


async def test_a9_cancelarla_avisa_al_retirado_con_su_partida_en_juego():
    """Given un retirado en una partida que ya salió / When se cancela / Then también él."""
    escenario, partida, retirado = await _con_un_retirado_que_ya_salio()
    buzon = Buzon(escenario.uow)

    await CancelCompetitionUseCase(
        escenario.uow, usuarios=USUARIOS_CON_GENERO, buzon=buzon
    ).execute(
        CancelCompetitionRequestDTO(competition_id=escenario.competicion.id.value),
        escenario.creador,
    )

    assert {*partida.user_ids, escenario.creador} <= buzon.una_dentro
    assert retirado in buzon.una_dentro


async def _reabre(escenario, buzon):
    await ReopenEnrollmentsUseCase(
        escenario.uow,
        zonas=escenario.zonas,
        reloj=lambda: escenario.ahora,
        usuarios=USUARIOS_CON_GENERO,
        buzon=buzon,
    ).execute(
        ReopenEnrollmentsRequestDTO(competition_id=escenario.competicion.id.value),
        escenario.creador,
    )


async def test_a10_reabrirla_avisa_al_retirado_con_su_partida_en_juego():
    """Given un retirado en una partida que ya salió / When se reabre / Then también él."""
    escenario, _, retirado = await _con_un_retirado_que_ya_salio()
    buzon = Buzon(escenario.uow)

    await _reabre(escenario, buzon)

    assert retirado in buzon.una_dentro


async def test_a11_volver_a_cerrarla_avisa_a_los_de_dentro():
    """
    Given reabierta, con la partida que ya salió (y su retirado)
    When se vuelve a cerrar
    Then el retirado y cada inscrito: lo suyo vuelve a contar con ella en juego
    """
    escenario, partida, retirado = await _con_un_retirado_que_ya_salio()
    await _reabre(escenario, Buzon(escenario.uow))
    buzon = Buzon(escenario.uow)

    await CloseEnrollmentsUseCase(escenario.uow, USUARIOS_CON_GENERO, buzon=buzon).execute(
        CloseEnrollmentsRequestDTO(competition_id=escenario.competicion.id.value),
        escenario.creador,
    )

    assert {*partida.user_ids, retirado, escenario.creador} <= buzon.una_dentro
