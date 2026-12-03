"""
Los partidos y partidas que esperan al jugador ahora mismo (ADR-063, caso 12).

Cuenta uno por partido (o partida de stroke play) en el que juega y que está en juego,
o que se juega hoy y ya ha llegado su hora de abrir; o en el que tiene hoyos del jugador
al que marca por validar. Una vez por partido aunque se den las dos cosas.

Recibe todo ya leído: no hace ninguna consulta, así que el número del icono no crece
con los partidos.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime

from src.modules.competition.application.ports.lo_que_espera_al_jugador_port import (
    PartidaAbierta,
)
from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.services.scoring_opening_service import (
    ScoringOpeningService,
)
from src.modules.competition.domain.value_objects.estado_de_tarjeta import EstadoDeTarjeta
from src.modules.competition.domain.value_objects.estado_partida import EstadoPartida
from src.modules.competition.domain.value_objects.match_id import MatchId
from src.modules.competition.domain.value_objects.match_status import MatchStatus
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.user.domain.value_objects.user_id import UserId


def _abre_hoy(
    ronda: Round | None, zonas: Mapping[GolfCourseId, str | None], ahora: datetime
) -> bool:
    """Si la ronda se juega hoy en la zona de su campo y ya es su hora (el dominio)."""
    if ronda is None:
        return False
    return ScoringOpeningService.is_open_today(
        ronda.round_date,
        ronda.session_type,
        ronda.hoja_de_salidas,
        zonas.get(ronda.golf_course_id),
        ahora,
    )


def _partido_espera(
    user_id: UserId,
    partido: Match,
    por_validar: set[tuple[MatchId, UserId]],
    ronda: Round | None,
    zonas: Mapping[GolfCourseId, str | None],
    ahora: datetime,
) -> bool:
    if partido.find_player(user_id) is None:
        return False
    # Los hoyos del jugador al que marca, por la regla del partido (`may_mark`: el
    # sorteo de marcadores, sin retirados)
    valida = any(
        (partido.id, otro) in por_validar and partido.may_mark(user_id, otro)
        for otro in partido.get_all_player_ids()
        if otro != user_id
    )
    if user_id in partido.withdrawn_player_ids:
        return valida
    # Con su tarjeta ya entregada no le toca jugar (como `mi_tarjeta` en stroke play); sin
    # ronda no se sabe el formato que decide de quién es la tarjeta, y se cuenta
    if ronda is not None and partido.has_submitted_scorecard(user_id, ronda.match_format):
        return valida
    en_juego = partido.status == MatchStatus.IN_PROGRESS or (
        partido.status == MatchStatus.SCHEDULED and _abre_hoy(ronda, zonas, ahora)
    )
    return en_juego or valida


def _partida_espera(
    partida: PartidaAbierta,
    ronda: Round | None,
    zonas: Mapping[GolfCourseId, str | None],
    ahora: datetime,
) -> bool:
    # Con la tarjeta entregada, retirado o sin presentarse ya no le toca jugar
    juega = partida.mi_tarjeta == EstadoDeTarjeta.JUGANDO and (
        partida.estado == EstadoPartida.IN_PROGRESS
        or (partida.estado == EstadoPartida.SCHEDULED and _abre_hoy(ronda, zonas, ahora))
    )
    return juega or partida.hoyos_por_validar


def partidos_que_esperan(
    user_id: UserId,
    partidos: Sequence[Match],
    por_validar: set[tuple[MatchId, UserId]],
    partidas: Sequence[PartidaAbierta],
    rondas: Mapping[RoundId, Round],
    zonas: Mapping[GolfCourseId, str | None],
    ahora: datetime,
) -> int:
    """Cuántos partidos y partidas esperan al jugador, uno por cada uno."""
    return sum(
        1
        for partido in partidos
        if _partido_espera(
            user_id, partido, por_validar, rondas.get(partido.round_id), zonas, ahora
        )
    ) + sum(
        1
        for partida in partidas
        if _partida_espera(partida, rondas.get(partida.round_id), zonas, ahora)
    )
