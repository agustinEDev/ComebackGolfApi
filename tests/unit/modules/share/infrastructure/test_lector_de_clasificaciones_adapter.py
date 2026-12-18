"""
Leer lo compartido con los casos de uso de competition (ADR-068, bloques A y B).

| Caso | Situación                                         | Resultado                            |
|------|---------------------------------------------------|--------------------------------------|
| A5   | General de una Ryder en juego                     | Marcador por equipos, LIVE           |
| A6   | Las reglas del dueño: pasa quién mira y si es admin| Tal cual al caso de uso              |
| A7   | NoPuedeVerloError / no existe                     | ShareTargetNotFoundError             |
| A9   | Torneo en inscripciones                           | Estado None (sin empezar)            |
| B3   | General de un Stableford terminado                | Tabla de puntos, FINAL               |
| B4   | General de un Medal                               | Golpes brutos y netos en cada fila   |
| A11  | Franja de stroke play                             | Su tabla, el día de la franja        |
| A12  | Franja que no es de stroke play                   | ShareTargetNotFoundError             |
| A14  | Enfrentamiento Ryder terminado                    | Jugadores, resultado, ganador        |
| A14  | Enfrentamiento en juego / sin empezar             | Cómo va y tras qué hoyo / None       |
| A14  | Enfrentamiento que no se ve con la llave          | ShareTargetNotFoundError             |
| C3   | Destino: torneo, franja o partido que existe      | Su torneo                            |
| C3   | Destino que ya no existe                          | None                                 |
| A8   | Torneo cancelado o en borrador                    | ShareTargetNotFoundError             |
| A14  | Terminado sin resultado guardado (walkover...)    | ShareNotAvailableError NO_RESULT     |
| A14  | En juego sin ningún hoyo                          | Estado None (sin empezar)            |
| B18  | Las filas en juego                                | Con los hoyos que lleva cada una     |
| G2   | Jugadores de un partido, uno sin cuenta           | `player_ids` alineados, con None     |
| R1   | General de un stroke play                         | Sin preguntar a la de la Ryder       |
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.partidas_dto import (
    StandingRowDTO,
    StandingsResponseDTO,
)
from src.modules.competition.application.dto.scoring_dto import (
    DecidedResultDTO,
    LeaderboardMatchDTO,
    LeaderboardPlayerDTO,
    LeaderboardResponseDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    PartidasError,
)
from src.modules.competition.application.services.lo_jugado_de_una_privada import NoPuedeVerloError
from src.modules.competition.domain.entities.competition import TournamentTypeError
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.match_status import MatchStatus
from src.modules.competition.domain.value_objects.round_status import RoundStatus
from src.modules.competition.domain.value_objects.tournament_type import TournamentType
from src.modules.share.application.exceptions import (
    MotivoNoDisponible,
    ShareNotAvailableError,
    ShareTargetNotFoundError,
)
from src.modules.share.application.ports.lectura_port import TablaLeida
from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    MarcadorRyder,
    PartidoRyder,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
from src.modules.share.infrastructure.adapters.clasificaciones_de_competition_adapter import (
    LectorDeClasificacionesAdapter,
)
from src.modules.share.infrastructure.adapters.destinos_adapter import DestinosAdapter
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio

TORNEO, FRANJA, PARTIDO = uuid4(), uuid4(), uuid4()
YO = UserId.generate()


class _Caso:
    """Un caso de uso de mentira: devuelve o lanza, y apunta con qué se le llamó."""

    def __init__(self, respuesta):
        self.respuesta = respuesta
        self.llamadas: list[tuple] = []

    async def execute(self, *args, **kwargs):
        self.llamadas.append((args, kwargs))
        if isinstance(self.respuesta, Exception):
            raise self.respuesta
        return self.respuesta


class _Repo:
    def __init__(self, cosas: dict):
        self.cosas = cosas

    async def find_by_id(self, id_):
        return self.cosas.get(id_.value if hasattr(id_, "value") else id_)


class _Uow(SimpleNamespace):
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None


def _competicion(tipo=TournamentType.RYDER_CUP, estado=CompetitionStatus.IN_PROGRESS):
    return SimpleNamespace(
        id=SimpleNamespace(value=TORNEO),
        name=SimpleNamespace(value="Copa de Invierno"),
        tournament_type=tipo,
        status=estado,
        dates=SimpleNamespace(start_date=date(2026, 12, 13)),
    )


def _uow(competicion=None, ronda=None, partido=None):
    return _Uow(
        competitions=_Repo({TORNEO: competicion} if competicion else {}),
        rounds=_Repo({FRANJA: ronda} if ronda else {}),
        matches=_Repo({PARTIDO: partido} if partido else {}),
    )


def _jugador(nombre: str) -> LeaderboardPlayerDTO:
    return LeaderboardPlayerDTO(user_id=str(uuid4()), user_name=nombre)


def _partido(estado="COMPLETED", result=None, standing=None, leading=None, hoyo=None):
    return LeaderboardMatchDTO(
        match_id=str(PARTIDO),
        match_number=3,
        match_format="FOURBALL",
        status=estado,
        current_hole=hoyo,
        standing=standing,
        leading_team=leading,
        team_a_players=[_jugador("Agustín E."), _jugador("Carlos M.")],
        team_b_players=[_jugador("Pablo G."), _jugador("Javier R.")],
        result=result,
    )


def _leaderboard(partidos=()):
    return LeaderboardResponseDTO(
        competition_id=str(TORNEO),
        competition_name="Copa de Invierno",
        team_a_name="Norte",
        team_b_name="Sur",
        team_a_points=8.5,
        team_b_points=5.5,
        matches=list(partidos),
    )


def _fila(puesto, nombre, valor, bruto=None, neto=None, user=None):
    return StandingRowDTO(
        position=puesto,
        tied=False,
        user_id=user or uuid4(),
        name=nombre,
        category=None,
        handicap=Decimal("10"),
        value=valor,
        cards=1,
        thru=18,
        status="CLASIFICADO",
        gross_strokes=bruto,
        net_strokes=neto,
    )


def _tabla(tipo="STABLEFORD", filas=()):
    return StandingsResponseDTO(
        tournament_type=tipo, scale="NETA", rule="ACCUMULATED", category=None, rows=list(filas)
    )


def _lector(uow, leaderboard=None, general=None, franja=None):
    return LectorDeClasificacionesAdapter(
        uow=uow,
        leaderboard=leaderboard or _Caso(TournamentTypeError("x")),
        general=general or _Caso(PartidasError("x")),
        franja=franja or _Caso(PartidasError("x")),
    )


async def test_a5_overall_of_a_live_ryder_is_the_team_score():
    """
    Given: una Ryder en juego
    When: se lee su general
    Then: el marcador por equipos, LIVE, con el nombre y el tipo del torneo
    """
    lector = _lector(_uow(_competicion()), leaderboard=_Caso(_leaderboard()))

    leida = await lector.lee(ShareScope.OVERALL, TORNEO, YO, False, kind=ShareKind.STANDINGS)

    assert leida.contenido == MarcadorRyder("Norte", "Sur", 8.5, 5.5)
    assert (leida.estado, leida.titulo, leida.subtitulo) == (
        EstadoDelJuego.LIVE,
        "Copa de Invierno",
        "Ryder Cup",
    )
    assert leida.player_ids == ()


async def test_a6_overall_reads_as_the_sharer_with_the_owner_rules():
    """
    Given: un admin que comparte
    When: se lee la general
    Then: el caso de uso de competition recibe quién mira y si es admin
    """
    leaderboard = _Caso(_leaderboard())
    lector = _lector(_uow(_competicion()), leaderboard=leaderboard)

    await lector.lee(ShareScope.OVERALL, TORNEO, YO, True, kind=ShareKind.STANDINGS)

    assert leaderboard.llamadas == [((str(TORNEO),), {"quien": YO, "es_admin": True})]


@pytest.mark.parametrize(
    "error", [NoPuedeVerloError(), CompetitionNotFoundError("x")], ids=["no-la-ve", "no-existe"]
)
async def test_a7_overall_that_cannot_be_seen_raises_not_found(error):
    """
    Given: una privada que no ve, o un torneo que no existe
    When: se lee
    Then: ShareTargetNotFoundError, el mismo para los dos
    """
    lector = _lector(_uow(_competicion()), leaderboard=_Caso(error))

    with pytest.raises(ShareTargetNotFoundError):
        await lector.lee(ShareScope.OVERALL, TORNEO, YO, False, kind=ShareKind.STANDINGS)


@pytest.mark.parametrize("estado", [CompetitionStatus.ACTIVE, CompetitionStatus.CLOSED])
async def test_a9_overall_not_started_has_no_state(estado):
    """
    Given: un torneo en inscripciones o cerrado sin empezar
    When: se lee
    Then: estado None (el caso de uso dirá NOT_STARTED)
    """
    lector = _lector(_uow(_competicion(estado=estado)), leaderboard=_Caso(_leaderboard()))

    assert (
        await lector.lee(ShareScope.OVERALL, TORNEO, YO, False, kind=ShareKind.STANDINGS)
    ).estado is None


async def test_b3_overall_of_a_finished_stableford_is_its_table():
    """
    Given: un Stableford terminado
    When: se lee su general
    Then: la tabla entera por puntos, con las cuentas de cada fila, FINAL
    """
    mia = uuid4()
    general = _Caso(_tabla(filas=[_fila(1, "Marta S.", 42), _fila(2, "Yo", 40, user=mia)]))
    lector = _lector(
        _uow(_competicion(TournamentType.STABLEFORD, CompetitionStatus.COMPLETED)),
        general=general,
    )

    leida = await lector.lee(ShareScope.OVERALL, TORNEO, YO, False, kind=ShareKind.STANDINGS)

    assert isinstance(leida.contenido, TablaLeida)
    assert leida.contenido.tipo is TipoDeTabla.STABLEFORD
    assert [(f.puesto, f.nombre, f.valor) for f in leida.contenido.filas] == [
        (1, "Marta S.", 42),
        (2, "Yo", 40),
    ]
    assert leida.contenido.filas[1].user_id == mia
    assert (leida.estado, leida.subtitulo) == (EstadoDelJuego.FINAL, "Stableford")
    assert general.llamadas == [((TORNEO,), {"quien": YO, "es_admin": False})]


async def test_b4_overall_of_a_medal_keeps_gross_and_net_strokes():
    """
    Given: un Medal en juego
    When: se lee su general
    Then: cada fila con sus golpes brutos y netos
    """
    general = _Caso(_tabla("MEDAL", [_fila(1, "A", 1, bruto=87, neto=73)]))
    lector = _lector(_uow(_competicion(TournamentType.MEDAL)), general=general)

    leida = await lector.lee(ShareScope.OVERALL, TORNEO, YO, False, kind=ShareKind.STANDINGS)

    (fila,) = leida.contenido.filas
    assert leida.contenido.tipo is TipoDeTabla.MEDAL
    assert (fila.golpes_brutos, fila.golpes_netos) == (87, 73)


@pytest.mark.parametrize(
    ("estado_ronda", "estado_torneo", "esperado"),
    [
        (RoundStatus.IN_PROGRESS, CompetitionStatus.IN_PROGRESS, EstadoDelJuego.LIVE),
        (RoundStatus.SCHEDULED, CompetitionStatus.IN_PROGRESS, EstadoDelJuego.LIVE),
        (RoundStatus.COMPLETED, CompetitionStatus.IN_PROGRESS, EstadoDelJuego.FINAL),
        (RoundStatus.SCHEDULED, CompetitionStatus.ACTIVE, None),
        (RoundStatus.IN_PROGRESS, CompetitionStatus.COMPLETED, EstadoDelJuego.FINAL),
    ],
)
async def test_a11_a13_round_standings_take_the_round_day_and_state(
    estado_ronda, estado_torneo, esperado
):
    """
    Given: una franja de stroke play
    When: se lee su clasificación
    Then: su tabla, con el día de la franja; terminada FINAL, en un torneo en juego LIVE
    """
    ronda = SimpleNamespace(
        competition_id=SimpleNamespace(value=TORNEO),
        round_date=date(2026, 12, 14),
        status=estado_ronda,
    )
    franja = _Caso(_tabla(filas=[_fila(1, "A", 40)]))
    lector = _lector(
        _uow(_competicion(TournamentType.STABLEFORD, estado_torneo), ronda=ronda), franja=franja
    )

    leida = await lector.lee(ShareScope.ROUND, FRANJA, YO, True, kind=ShareKind.STANDINGS)

    assert (leida.estado, leida.dia) == (esperado, date(2026, 12, 14))
    assert franja.llamadas == [((FRANJA,), {"quien": YO, "es_admin": True})]


@pytest.mark.parametrize("error", [PartidasError("x"), NoPuedeVerloError()])
async def test_a12_round_that_is_not_stroke_play_or_cannot_be_seen_raises(error):
    """
    Given: una sesión que no es una franja de stroke play, o una privada que no ve
    When: se lee
    Then: ShareTargetNotFoundError
    """
    lector = _lector(_uow(_competicion()), franja=_Caso(error))

    with pytest.raises(ShareTargetNotFoundError):
        await lector.lee(ShareScope.ROUND, FRANJA, YO, False, kind=ShareKind.STANDINGS)


def _uow_del_partido(estado=MatchStatus.COMPLETED):
    partido = SimpleNamespace(round_id=SimpleNamespace(value=FRANJA), status=estado)
    ronda = SimpleNamespace(
        competition_id=SimpleNamespace(value=TORNEO),
        round_date=date(2026, 12, 13),
        status=RoundStatus.IN_PROGRESS,
    )
    return _uow(_competicion(), ronda=ronda, partido=partido)


async def test_a14_finished_ryder_match_gives_players_result_and_winner():
    """
    Given: un fourball terminado 2&1 para el equipo A
    When: se lee el enfrentamiento
    Then: sus jugadores, el resultado, el ganador, FINAL, y las cuentas de los cuatro
    """
    partido = _partido(result=DecidedResultDTO(winner="A", score="2&1"))
    lector = _lector(_uow_del_partido(), leaderboard=_Caso(_leaderboard([partido])))

    leida = await lector.lee(ShareScope.RYDER_MATCH, PARTIDO, YO, False, kind=ShareKind.STANDINGS)

    assert leida.contenido == PartidoRyder(
        "FOURBALL",
        "Norte",
        "Sur",
        ("Agustín E.", "Carlos M."),
        ("Pablo G.", "Javier R."),
        "2&1",
        "A",
        None,
    )
    assert leida.estado is EstadoDelJuego.FINAL
    assert len(leida.player_ids) == 4
    assert leida.dia == date(2026, 12, 13)


async def test_a14_live_ryder_match_says_how_it_goes():
    """
    Given: un partido en juego, 3UP para B tras el 12
    When: se lee
    Then: «3UP», B delante, tras el 12, LIVE
    """
    partido = _partido("IN_PROGRESS", standing="3UP", leading="B", hoyo=12)
    lector = _lector(
        _uow_del_partido(MatchStatus.IN_PROGRESS), leaderboard=_Caso(_leaderboard([partido]))
    )

    leida = await lector.lee(ShareScope.RYDER_MATCH, PARTIDO, YO, False, kind=ShareKind.STANDINGS)

    assert (leida.contenido.resultado, leida.contenido.ganador, leida.contenido.hoyos) == (
        "3UP",
        "B",
        12,
    )
    assert leida.estado is EstadoDelJuego.LIVE


async def test_a14_scheduled_ryder_match_has_no_state():
    """
    Given: un partido sin empezar
    When: se lee
    Then: estado None
    """
    partido = _partido("SCHEDULED")
    lector = _lector(
        _uow_del_partido(MatchStatus.SCHEDULED), leaderboard=_Caso(_leaderboard([partido]))
    )

    assert (
        await lector.lee(ShareScope.RYDER_MATCH, PARTIDO, YO, False, kind=ShareKind.STANDINGS)
    ).estado is None


@pytest.mark.parametrize("hay_partido", [False, True])
async def test_a14_ryder_match_not_visible_or_missing_raises(hay_partido):
    """
    Given: un partido que no sale en su clasificación (con la llave solo los de amigos), o
        que no existe
    When: se lee
    Then: ShareTargetNotFoundError
    """
    uow = _uow_del_partido() if hay_partido else _uow(_competicion())
    lector = _lector(uow, leaderboard=_Caso(_leaderboard([])))

    with pytest.raises(ShareTargetNotFoundError):
        await lector.lee(ShareScope.RYDER_MATCH, PARTIDO, YO, False, kind=ShareKind.STANDINGS)


PARTIDA, RAPIDA = uuid4(), uuid4()


def _destinos(hay: bool = True) -> DestinosAdapter:
    competicion = _uow_del_partido() if hay else _uow()
    competicion.partidas = _Repo(
        {PARTIDA: SimpleNamespace(competition_id=SimpleNamespace(value=TORNEO))} if hay else {}
    )
    rapidas = _Uow(quick_matches=_Repo({RAPIDA: SimpleNamespace()} if hay else {}))
    return DestinosAdapter(competicion, rapidas)


@pytest.mark.parametrize(
    ("scope", "destino", "ruta"),
    [
        (ShareScope.OVERALL, TORNEO, f"/competitions/{TORNEO}/leaderboard"),
        (ShareScope.ROUND, FRANJA, f"/competitions/{TORNEO}"),
        (ShareScope.RYDER_MATCH, PARTIDO, f"/competitions/{TORNEO}"),
        (ShareScope.STROKE_GROUP, PARTIDA, f"/competitions/{TORNEO}"),
        (ShareScope.QUICK_MATCH, RAPIDA, f"/quick-matches/{RAPIDA}/shared"),
        (ShareScope.PROFILE, uuid4(), None),
    ],
    ids=lambda v: v.value if isinstance(v, ShareScope) else "-",
)
async def test_c3_target_that_exists_gives_its_screen(scope, destino, ruta):
    """
    Given: un torneo, una franja, un partido, una partida de stroke play, una partida rápida
        que existen, o unas estadísticas
    When: se pregunta por su destino
    Then: la general, la clasificación de su torneo (#189); lo demás, la pantalla de su
        torneo o de la partida rápida; las estadísticas, ninguna
    """
    vivo = await _destinos().pantalla_de(scope, destino)

    assert vivo is not None and vivo.ruta == ruta


@pytest.mark.parametrize("scope", [s for s in ShareScope if s is not ShareScope.PROFILE])
async def test_c3_target_that_is_gone_gives_none(scope):
    """
    Given: un destino borrado (torneo, franja, partido o partida regenerados, rápida purgada)
    When: se pregunta
    Then: None
    """
    assert await _destinos(hay=False).pantalla_de(scope, uuid4()) is None


@pytest.mark.parametrize("estado", [CompetitionStatus.CANCELLED, CompetitionStatus.DRAFT])
@pytest.mark.parametrize("scope", [ShareScope.OVERALL, ShareScope.ROUND])
async def test_a8_cancelled_or_draft_competition_is_not_found(estado, scope):
    """
    Given: un torneo cancelado o en borrador (aunque sea público)
    When: se lee su general o una franja
    Then: ShareTargetNotFoundError, como si no existiera (no «sin empezar»)
    """
    ronda = SimpleNamespace(
        competition_id=SimpleNamespace(value=TORNEO),
        round_date=date(2026, 12, 14),
        status=RoundStatus.SCHEDULED,
    )
    lector = _lector(
        _uow(_competicion(TournamentType.STABLEFORD, estado), ronda=ronda),
        general=_Caso(_tabla(filas=[_fila(1, "A", 40)])),
        franja=_Caso(_tabla(filas=[_fila(1, "A", 40)])),
    )

    with pytest.raises(ShareTargetNotFoundError):
        await lector.lee(
            scope,
            TORNEO if scope is ShareScope.OVERALL else FRANJA,
            YO,
            False,
            kind=ShareKind.STANDINGS,
        )


async def test_r1_overall_of_a_stroke_play_does_not_ask_the_ryder_one():
    """
    Given: un Stableford
    When: se lee su general
    Then: solo la general de stroke play; la de la Ryder ni se llama
    """
    leaderboard = _Caso(_leaderboard())
    lector = _lector(
        _uow(_competicion(TournamentType.STABLEFORD)),
        leaderboard=leaderboard,
        general=_Caso(_tabla(filas=[_fila(1, "A", 40)])),
    )

    await lector.lee(ShareScope.OVERALL, TORNEO, YO, False, kind=ShareKind.STANDINGS)

    assert leaderboard.llamadas == []


@pytest.mark.parametrize("estado", ["COMPLETED", "WALKOVER", "CONCEDED"])
async def test_a14_finished_match_without_result_cannot_be_shared(estado):
    """
    Given: un partido terminado sin resultado que enseñar
    When: se lee
    Then: ShareNotAvailableError NO_RESULT: nunca un «AS» inventado
    """
    partido = _partido(estado, result=None)
    lector = _lector(
        _uow_del_partido(MatchStatus(estado)), leaderboard=_Caso(_leaderboard([partido]))
    )

    with pytest.raises(ShareNotAvailableError) as error:
        await lector.lee(ShareScope.RYDER_MATCH, PARTIDO, YO, False, kind=ShareKind.STANDINGS)

    assert error.value.reason is MotivoNoDisponible.NO_RESULT


async def test_a14_live_match_without_any_hole_has_no_state():
    """
    Given: un partido empezado sin ningún hoyo anotado
    When: se lee
    Then: estado None (sin empezar): no hay resultado que enseñar
    """
    partido = _partido("IN_PROGRESS")
    lector = _lector(
        _uow_del_partido(MatchStatus.IN_PROGRESS), leaderboard=_Caso(_leaderboard([partido]))
    )

    assert (
        await lector.lee(ShareScope.RYDER_MATCH, PARTIDO, YO, False, kind=ShareKind.STANDINGS)
    ).estado is None


async def test_b18_rows_carry_their_holes_played():
    """
    Given: una franja donde uno lleva 12 hoyos
    When: se lee
    Then: su fila lo lleva
    """
    fila = _fila(1, "A", 40).model_copy(update={"thru": 12})
    ronda = SimpleNamespace(
        competition_id=SimpleNamespace(value=TORNEO),
        round_date=date(2026, 12, 14),
        status=RoundStatus.SCHEDULED,
    )
    lector = _lector(
        _uow(_competicion(TournamentType.STABLEFORD), ronda=ronda),
        franja=_Caso(_tabla(filas=[fila])),
    )

    leida = await lector.lee(ShareScope.ROUND, FRANJA, YO, False, kind=ShareKind.STANDINGS)

    assert leida.contenido.filas[0].tras == 12


async def test_g2_match_player_ids_are_aligned_with_a_none_for_no_account():
    """
    Given: un partido terminado con un jugador sin id (como lo ve un visitante)
    When: se lee
    Then: `player_ids` en su orden (A y luego B), con None en su sitio
    """
    partido = _partido(result=DecidedResultDTO(winner="A", score="2&1"))
    partido.team_b_players[0].user_id = None
    lector = _lector(_uow_del_partido(), leaderboard=_Caso(_leaderboard([partido])))

    leida = await lector.lee(ShareScope.RYDER_MATCH, PARTIDO, YO, False, kind=ShareKind.STANDINGS)

    assert len(leida.player_ids) == 4
    assert leida.player_ids[2] is None and leida.player_ids[3] is not None
