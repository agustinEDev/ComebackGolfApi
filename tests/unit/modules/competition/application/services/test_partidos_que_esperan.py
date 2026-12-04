"""
Qué partidos ponen el número del icono (ADR-063, caso 12 de la tabla).

Una vez por partido, sea por estar en juego o por tener hoyos del rival por validar.

    #    partido o partida                                        | cuenta
    -----|-------------------------------------------------------|-------
    P1   partido IN_PROGRESS                                     | 1
    P2   partido SCHEDULED de hoy, pasada su hora (6:00 Madrid)  | 1
    P3   partido SCHEDULED de hoy, antes de su hora              | 0
    P4   partido SCHEDULED de mañana                             | 0
    P5   partido en el que no juega                              | 0
    P6   partido IN_PROGRESS del que se retiró                   | 0
    P7   partido IN_PROGRESS con un hoyo del rival por validar   | 1, no 2
    P8   partido de una ronda que no llegó (sin ronda)           | solo si está en juego
    P9   partido IN_PROGRESS con mi tarjeta ya entregada         | 0
    P10  mi tarjeta entregada y un hoyo del rival por validar    | 1
    S1   partida IN_PROGRESS jugando                             | 1
    S2   partida SCHEDULED de hoy pasada su primera salida       | 1
    S3   partida SCHEDULED de hoy antes de su primera salida     | 0
    S4   partida IN_PROGRESS con la tarjeta entregada            | 0
    S5   partida con la tarjeta entregada y hoyos por validar    | 1
    S6   partida IN_PROGRESS jugando y con hoyos por validar     | 1, no 2
    S7   partida IN_PROGRESS retirado                            | 0
"""

from datetime import UTC, date, datetime, time

import pytest

from src.modules.competition.application.ports.lo_que_espera_al_jugador_port import (
    PartidaAbierta,
)
from src.modules.competition.application.services.partidos_que_esperan import (
    partidos_que_esperan,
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
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.match_format import MatchFormat

HOY = date(2026, 12, 5)
MANANA = date(2026, 12, 6)
# 10:00 en Madrid
AHORA = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
CAMPO = GolfCourseId.generate()
ZONAS = {CAMPO: "Europe/Madrid"}

YO = UserId.generate()
COMPI = UserId.generate()
RIVAL = UserId.generate()
OTRO_RIVAL = UserId.generate()


def _jugador(user_id: UserId) -> MatchPlayer:
    return MatchPlayer.create(
        user_id=user_id, playing_handicap=10, tee_color=TeeColor.YELLOW, strokes_received=[]
    )


def _ronda(dia: date = HOY, sesion: SessionType = SessionType.MORNING, hoja=None) -> Round:
    if hoja is not None:
        return Round.create_franja(CompetitionId.generate(), CAMPO, dia, sesion, hoja)
    return Round.create(CompetitionId.generate(), CAMPO, dia, sesion, MatchFormat.SINGLES)


def _partido(ronda: Round, *, en_juego: bool, yo_juego: bool = True) -> Match:
    mio = YO if yo_juego else UserId.generate()
    partido = Match.create(ronda.id, 1, [_jugador(mio)], [_jugador(RIVAL)])
    if en_juego:
        partido.start()
    return partido


def _cuenta(partidos=(), rondas=(), por_validar=frozenset(), partidas=(), ahora=AHORA) -> int:
    return partidos_que_esperan(
        YO,
        list(partidos),
        set(por_validar),
        list(partidas),
        {r.id: r for r in rondas},
        ZONAS,
        ahora,
    )


def test_match_in_progress_counts_once():
    """P1. Given un partido en juego / When se cuenta / Then 1."""
    ronda = _ronda()
    assert _cuenta([_partido(ronda, en_juego=True)], [ronda]) == 1


def test_match_scheduled_today_past_opening_counts():
    """P2. Given un partido de esta mañana y son las 10:00 / When se cuenta / Then 1."""
    ronda = _ronda()
    assert _cuenta([_partido(ronda, en_juego=False)], [ronda]) == 1


def test_match_scheduled_today_before_opening_does_not_count():
    """P3. Given un partido de esta tarde (abre a las 12:00) y son las 10:00 / Then 0."""
    ronda = _ronda(sesion=SessionType.AFTERNOON)
    assert _cuenta([_partido(ronda, en_juego=False)], [ronda]) == 0


def test_match_scheduled_tomorrow_does_not_count():
    """P4. Given un partido de mañana / When se cuenta hoy / Then 0."""
    ronda = _ronda(dia=MANANA)
    assert _cuenta([_partido(ronda, en_juego=False)], [ronda]) == 0


def test_match_where_user_does_not_play_does_not_count():
    """P5. Given un partido en juego de otros / When se cuenta / Then 0."""
    ronda = _ronda()
    assert _cuenta([_partido(ronda, en_juego=True, yo_juego=False)], [ronda]) == 0


def test_match_in_progress_withdrawn_does_not_count():
    """P6. Given un fourball en juego del que me retiré / When se cuenta / Then 0."""
    ronda = _ronda()
    partido = Match.create(
        ronda.id, 1, [_jugador(YO), _jugador(COMPI)], [_jugador(RIVAL), _jugador(OTRO_RIVAL)]
    )
    partido.start()
    partido.withdraw_player(YO, MatchFormat.FOURBALL)

    assert _cuenta([partido], [ronda], {(partido.id, RIVAL)}) == 0


def test_match_in_progress_with_rival_holes_to_validate_counts_once():
    """P7. Given un partido en juego con un hoyo del rival por validar / Then 1, no 2."""
    ronda = _ronda()
    partido = _partido(ronda, en_juego=True)

    assert _cuenta([partido], [ronda], {(partido.id, RIVAL)}) == 1


def test_match_in_progress_with_my_scorecard_submitted_does_not_count():
    """P9. Given un partido en juego en el que ya entregué mi tarjeta / Then 0."""
    ronda = _ronda()
    partido = _partido(ronda, en_juego=True)
    partido.submit_scorecard(YO, MatchFormat.SINGLES)

    assert _cuenta([partido], [ronda]) == 0


def test_match_scorecard_submitted_with_rival_holes_to_validate_counts():
    """P10. Given mi tarjeta entregada y un hoyo del rival por validar / Then 1."""
    ronda = _ronda()
    partido = _partido(ronda, en_juego=True)
    partido.submit_scorecard(YO, MatchFormat.SINGLES)

    assert _cuenta([partido], [ronda], {(partido.id, RIVAL)}) == 1


def test_match_without_its_round_counts_only_in_progress():
    """P8. Given partidos sin su ronda / When se cuenta / Then solo el que está en juego."""
    ronda = _ronda()
    en_juego = _partido(ronda, en_juego=True)
    programado = _partido(ronda, en_juego=False)

    assert _cuenta([en_juego, programado], []) == 1


def _partida(
    estado: EstadoPartida,
    tarjeta: EstadoDeTarjeta = EstadoDeTarjeta.JUGANDO,
    hoyos: bool = False,
    ronda: Round | None = None,
) -> tuple[PartidaAbierta, Round]:
    ronda = ronda or _ronda(hoja=HojaDeSalidas(time(9, 30), time(10, 30), 5, 4))
    return PartidaAbierta(PartidaId.generate(), ronda.id, estado, tarjeta, hoyos), ronda


def test_tee_group_in_progress_playing_counts():
    """S1. Given una partida en juego / When se cuenta / Then 1."""
    partida, ronda = _partida(EstadoPartida.IN_PROGRESS)
    assert _cuenta(partidas=[partida], rondas=[ronda]) == 1


def test_tee_group_scheduled_past_first_tee_time_counts():
    """S2. Given una partida de hoy con la primera salida a las 9:30 y son las 10:00 / Then 1."""
    partida, ronda = _partida(EstadoPartida.SCHEDULED)
    assert _cuenta(partidas=[partida], rondas=[ronda]) == 1


def test_tee_group_scheduled_before_first_tee_time_does_not_count():
    """S3. Given la primera salida a las 11:00 y son las 10:00 / Then 0 (aunque sea mañana)."""
    ronda = _ronda(hoja=HojaDeSalidas(time(11, 0), time(12, 0), 5, 4))
    partida, _ = _partida(EstadoPartida.SCHEDULED, ronda=ronda)
    assert _cuenta(partidas=[partida], rondas=[ronda]) == 0


@pytest.mark.parametrize(
    "tarjeta", [EstadoDeTarjeta.ENTREGADA, EstadoDeTarjeta.RETIRADO, EstadoDeTarjeta.NO_PRESENTADO]
)
def test_tee_group_in_progress_with_card_closed_does_not_count(tarjeta):
    """S4 y S7. Given una partida en juego con mi tarjeta cerrada / Then 0."""
    partida, ronda = _partida(EstadoPartida.IN_PROGRESS, tarjeta)
    assert _cuenta(partidas=[partida], rondas=[ronda]) == 0


def test_tee_group_card_submitted_with_holes_to_validate_counts():
    """S5. Given mi tarjeta entregada y hoyos de mi marcado por validar / Then 1."""
    partida, ronda = _partida(EstadoPartida.IN_PROGRESS, EstadoDeTarjeta.ENTREGADA, hoyos=True)
    assert _cuenta(partidas=[partida], rondas=[ronda]) == 1


def test_tee_group_playing_with_holes_to_validate_counts_once():
    """S6. Given una partida en juego y con hoyos por validar / Then 1, no 2."""
    partida, ronda = _partida(EstadoPartida.IN_PROGRESS, hoyos=True)
    assert _cuenta(partidas=[partida], rondas=[ronda]) == 1


def test_matches_and_tee_groups_add_up():
    """Given dos partidos en juego y una partida en juego / When se cuenta / Then 3."""
    ronda = _ronda()
    partida, franja = _partida(EstadoPartida.IN_PROGRESS)
    partidos = [_partido(ronda, en_juego=True), _partido(ronda, en_juego=True)]

    assert _cuenta(partidos, [ronda, franja], partidas=[partida]) == 3
