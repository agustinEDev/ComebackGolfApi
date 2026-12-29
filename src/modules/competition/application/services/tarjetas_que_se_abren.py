"""
Servicio: Las tarjetas de cada jugador que se abren desde la clasificación.

Tocar a un jugador en la clasificación abre su tarjeta (29 dic 2026). La fila
dice en qué partidas hay algo suyo que ver, por calendario, y solo las que
quien mira puede abrir: las mismas que le dejaría leer `scoring-view` (tabla
del 27 oct 2026). Sin nada anotado en su tarjeta no hay nada que abrir.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from src.modules.competition.application.services.lo_jugado_de_una_privada import LoJugadoQueVe
from src.modules.competition.application.services.participantes_de_la_clasificacion import (
    por_calendario,
)
from src.modules.competition.domain.entities.golpe_de_partida import GolpeDePartida
from src.modules.competition.domain.entities.partida import Partida
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.value_objects.partida_id import PartidaId
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.user.domain.value_objects.user_id import UserId


@dataclass(frozen=True)
class TarjetaQueSeAbre:
    """Una tarjeta con algo anotado: su partida y la jornada en que se jugó."""

    partida_id: PartidaId
    round_id: RoundId
    fecha: date
    sesion: str


def tarjetas_que_se_abren(
    partidas: Sequence[Partida],
    golpes: Sequence[GolpeDePartida],
    franjas: Mapping[RoundId, Round],
    ve: LoJugadoQueVe | None,
) -> dict[UserId, tuple[TarjetaQueSeAbre, ...]]:
    """
    Por jugador, sus tarjetas con algo anotado, en orden de calendario. `ve` es lo
    que ve de lo jugado quien mira; sin él (un visitante sin sesión), ninguna.
    """
    if ve is None:
        return {}
    con_algo = {(g.partida_id, g.user_id) for g in golpes if g.apuntado}

    abren: dict[UserId, list[TarjetaQueSeAbre]] = {}
    # En el mismo orden que sus tarjetas en la clasificación
    for partida in por_calendario(partidas, franjas):
        franja = franjas[partida.round_id]
        # Sin hoja de salidas `scoring-view` no la enseña: no se ofrece (revisor)
        if franja.hoja_de_salidas is None or not ve.ve_la_partida(partida.user_ids):
            continue
        for user_id in partida.user_ids:
            if (partida.id, user_id) in con_algo:
                abren.setdefault(user_id, []).append(
                    TarjetaQueSeAbre(
                        partida.id, franja.id, franja.round_date, franja.session_type.value
                    )
                )
    return {user_id: tuple(tarjetas) for user_id, tarjetas in abren.items()}
