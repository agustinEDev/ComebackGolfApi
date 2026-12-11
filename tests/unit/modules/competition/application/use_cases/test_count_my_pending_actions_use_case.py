"""
Lo que espera a un jugador en las competiciones (ADR-063, casos 11, 12, 14 y 15).

    #   caso                                                        | resultado
    ----|----------------------------------------------------------|-----------------------
    C1  los recuentos de la consulta                                 | uno por tipo
    C2  sin pistas                                                   | ni sobres, ni hándicaps,
                                                                     |   ni plazas: no se calculan
    C3  con pistas                                                   | los de la web, contados
                                                                     |   como la tarjeta (uno por
                                                                     |   elemento; hándicaps como
                                                                     |   organizador + jugador)
    C4  las invitaciones                                             | con el correo verificado y
                                                                     |   el reloj UTC sin zona
    C5  un partido en juego y una partida de hoy abierta             | 2, con la zona del campo
    C6  sin partidos ni partidas                                     | ni rondas ni zonas
"""

from datetime import UTC, date, datetime, time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.competition_dto import MyHandicapsNotUpdatedDTO
from src.modules.competition.application.dto.pending_actions_dto import (
    CountMyPendingActionsRequestDTO,
)
from src.modules.competition.application.ports.competition_timezone import ICompetitionTimezone
from src.modules.competition.application.ports.lo_que_espera_al_jugador_port import (
    ILoQueEsperaAlJugador,
    PartidaAbierta,
    PistasDeLoPendiente,
)
from src.modules.competition.application.use_cases.count_my_pending_actions_use_case import (
    CountMyPendingActionsUseCase,
)
from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.estado_de_tarjeta import EstadoDeTarjeta
from src.modules.competition.domain.value_objects.estado_partida import EstadoPartida
from src.modules.competition.domain.value_objects.hoja_de_salidas import HojaDeSalidas
from src.modules.competition.domain.value_objects.match_player import MatchPlayer
from src.modules.competition.domain.value_objects.partida_id import PartidaId
from src.modules.competition.domain.value_objects.session_type import SessionType
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.match_format import MatchFormat

pytestmark = pytest.mark.asyncio

YO = UserId.generate()
CAMPO = GolfCourseId.generate()
# 10:00 en Madrid
AHORA = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


class _Consulta(ILoQueEsperaAlJugador):
    """La consulta con lo que diga cada test, apuntando cómo la llamaron."""

    def __init__(self, pistas=PistasDeLoPendiente(False, False, False), partidos=(), partidas=()):
        self._pistas = pistas
        self._partidos = list(partidos)
        self._partidas = list(partidas)
        self.invitaciones_con: tuple | None = None
        self.ventana: tuple | None = None

    async def invitaciones_por_contestar(self, user_id, email_verificado, ahora):
        self.invitaciones_con = (user_id, email_verificado, ahora)
        return ["inv-1", "inv-2"]

    async def solicitudes_por_aprobar(self, user_id):
        # Tres competiciones con solicitudes; una con dos
        return [("c1", "u1"), ("c1", "u2"), ("c2", "u3"), ("c3", "u4")]

    async def sesiones_sin_partidos(self, user_id):
        return 1

    async def pistas(self, user_id):
        return self._pistas

    async def partidos_abiertos(self, user_id, desde, hasta):
        self.ventana = (desde, hasta)
        return self._partidos

    async def hoyos_por_validar(self, match_ids):
        return set()

    async def partidas_abiertas(self, user_id, desde, hasta):
        return self._partidas


class _Zonas(ICompetitionTimezone):
    def __init__(self):
        self.pedidas: list = []

    async def for_competition(self, competition):
        return None

    async def for_course(self, golf_course_id):
        self.pedidas.append(golf_course_id)
        return "Europe/Madrid"


def _web(sobres=(), handicaps=None, plazas=()):
    return (
        AsyncMock(execute=AsyncMock(return_value=list(sobres))),
        AsyncMock(
            execute=AsyncMock(
                return_value=handicaps or MyHandicapsNotUpdatedDTO(as_organizer=[], as_player=[])
            )
        ),
        AsyncMock(execute=AsyncMock(return_value=list(plazas))),
    )


def _caso(consulta, uow=None, zonas=None, web=None):
    sobres, handicaps, plazas = web or _web()
    caso = CountMyPendingActionsUseCase(
        uow or InMemoryUnitOfWork(),
        consulta,
        zonas or _Zonas(),
        sobres,
        handicaps,
        plazas,
        reloj=lambda: AHORA,
    )
    return caso, (sobres, handicaps, plazas)


def _pide(email: str | None = None) -> CountMyPendingActionsRequestDTO:
    return CountMyPendingActionsRequestDTO(user_id=str(YO.value), verified_email=email)


async def test_counts_come_from_the_query_one_per_type():
    """
    C1. Given la consulta con 2 invitaciones, 3 solicitudes y 1 sesión sin partidos
    When: Se cuenta
    Then: Cada tipo con lo suyo, y el total es la suma
    """
    caso, _ = _caso(_Consulta())

    r = await caso.execute(_pide())

    assert (r.invitations, r.enrollment_requests, r.sessions_without_matches) == (2, 3, 1)
    assert r.invitation_ids == ["inv-1", "inv-2"]
    # Una por competición; y cada solicitud, para no contar su aviso otra vez (ADR-066)
    assert r.enrollment_request_entries == [
        ["c1", "u1"],
        ["c1", "u2"],
        ["c2", "u3"],
        ["c3", "u4"],
    ]
    assert r.total == 6


async def test_without_hints_the_web_use_cases_are_not_called():
    """
    C2. Given ninguna pista
    When: Se cuenta
    Then: Ni sobres, ni hándicaps, ni plazas, y sus casos de uso ni se llaman
    """
    caso, (sobres, handicaps, plazas) = _caso(_Consulta())

    r = await caso.execute(_pide())

    assert (r.envelopes, r.handicaps_not_updated, r.assigned_places) == (0, 0, 0)
    sobres.execute.assert_not_awaited()
    handicaps.execute.assert_not_awaited()
    plazas.execute.assert_not_awaited()


async def test_with_hints_counts_like_the_web_card():
    """
    C3. Given las tres pistas; 2 sobres, 1 competición como organizador y 2 como jugador
        sin actualizar, y 1 plaza
    When: Se cuenta
    Then: 2 sobres, 3 hándicaps (organizador + jugador, una por competición) y 1 plaza; y
          de qué franja es la plaza y de qué competiciones los hándicaps (sus avisos en
          Actividad no cuentan otra vez, ADR-063)
    """
    org, j1, j2, franja = uuid4(), uuid4(), uuid4(), uuid4()
    handicaps = MyHandicapsNotUpdatedDTO.model_construct(
        as_organizer=[SimpleNamespace(competition_id=org)],
        as_player=[SimpleNamespace(competition_id=j1), SimpleNamespace(competition_id=j2)],
    )
    web = _web(sobres=["s1", "s2"], handicaps=handicaps, plazas=[SimpleNamespace(round_id=franja)])
    caso, _ = _caso(_Consulta(pistas=PistasDeLoPendiente(True, True, True)), web=web)

    r = await caso.execute(_pide())

    assert (r.envelopes, r.handicaps_not_updated, r.assigned_places) == (2, 3, 1)
    assert r.assigned_place_round_ids == [str(franja)]
    assert r.handicaps_competition_ids_as_organizer == [str(org)]
    assert r.handicaps_competition_ids_as_player == [str(j1), str(j2)]
    for usado in web:
        usado.execute.assert_awaited_once_with(YO)


async def test_invitations_use_verified_email_and_naive_utc_clock():
    """
    C4. Given un correo verificado
    When: Se cuenta
    Then: La consulta de invitaciones lo recibe, con la hora en UTC sin zona (la de
          `Invitation.is_expired`)
    """
    consulta = _Consulta()
    caso, _ = _caso(consulta)

    await caso.execute(_pide("ana@example.com"))

    assert consulta.invitaciones_con == (YO, "ana@example.com", datetime(2026, 12, 5, 9, 0))


def _jugador(user_id):
    return MatchPlayer.create(
        user_id=user_id, playing_handicap=10, tee_color=TeeColor.YELLOW, strokes_received=[]
    )


async def test_match_in_progress_and_open_tee_group_count_with_course_zone():
    """
    C5. Given un partido en juego y una partida de hoy con la primera salida a las 9:30
        en Madrid, y son las 10:00 allí
    When: Se cuenta
    Then: 2, con las zonas de los campos pedidas y la ventana de un día a cada lado
    """
    uow = InMemoryUnitOfWork()
    ronda = Round.create(
        CompetitionId.generate(),
        CAMPO,
        date(2026, 12, 5),
        SessionType.AFTERNOON,
        MatchFormat.SINGLES,
    )
    franja = Round.create_franja(
        CompetitionId.generate(),
        CAMPO,
        date(2026, 12, 5),
        SessionType.MORNING,
        HojaDeSalidas(time(9, 30), time(10, 30), 5, 4),
    )
    async with uow:
        await uow.rounds.add(ronda)
        await uow.rounds.add(franja)
    partido = Match.create(ronda.id, 1, [_jugador(YO)], [_jugador(UserId.generate())])
    partido.start()
    partida = PartidaAbierta(
        PartidaId.generate(),
        franja.id,
        EstadoPartida.SCHEDULED,
        EstadoDeTarjeta.JUGANDO,
        hoyos_por_validar=False,
    )
    consulta = _Consulta(partidos=[partido], partidas=[partida])
    zonas = _Zonas()
    caso, _ = _caso(consulta, uow=uow, zonas=zonas)

    r = await caso.execute(_pide())

    assert r.matches == 2
    assert zonas.pedidas == [CAMPO]
    assert consulta.ventana == (date(2026, 12, 4), date(2026, 12, 6))


async def test_without_matches_reads_no_rounds_nor_zones():
    """
    C6. Given ni partidos ni partidas
    When: Se cuenta
    Then: 0 partidos, sin pedir zonas
    """
    zonas = _Zonas()
    caso, _ = _caso(_Consulta(), zonas=zonas)

    r = await caso.execute(_pide())

    assert r.matches == 0
    assert zonas.pedidas == []
