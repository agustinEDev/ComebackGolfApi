"""
Cerrar las partidas sin acabar de una franja de stroke play (P3, la red).

Lo mismo lo pida el organizador o lo haga sola la vuelta de cada hora, pasado
el plazo (28 dic 2026): las tarjetas aún en juego quedan entregadas si están
completas, no presentado si nadie les anotó ningún golpe, y retirado el resto.

La vuelta de cada hora deja en paz las partidas tocadas hace menos de un día
(`descansa`): el organizador que reabre una tarjeta para corregirla tiene ese
margen. El organizador, al cerrar a mano, las cierra todas.

Quien llama trae la competición ya bloqueada: lo que reabre una tarjeta o
termina la competición la bloquea antes que sus partidas.
"""

from datetime import datetime

from src.modules.competition.domain.entities.golpe_de_partida import GolpeDePartida
from src.modules.competition.domain.entities.partida import Partida
from src.modules.competition.domain.policies.cierre_de_la_franja import descansa
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.jugador_de_partida import HOYOS
from src.modules.competition.domain.value_objects.partida_id import PartidaId
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.user.domain.value_objects.user_id import UserId


async def cerrar_las_partidas_sin_acabar(
    uow: CompetitionUnitOfWorkInterface,
    round_id: RoundId,
    salvo_las_tocadas_antes_de: datetime | None = None,
) -> tuple[list[Partida], list[Partida]]:
    """
    Cierra y guarda las que no han acabado.

    Args:
        salvo_las_tocadas_antes_de: La hora de la vuelta automática: las partidas
            guardadas, o con algún golpe cambiado, hace menos del margen se dejan
            como están. Sin ella (el organizador), se cierran todas

    Returns:
        (todas las de la franja, las que ha cerrado)
    """
    # Cada partida, bloqueada antes de decidir, y los golpes leídos
    # después: anotar, entregar o retirarse bloquean la partida, y sin
    # esto un 18 anotado a la vez quedaría como retirado
    partidas = [
        bloqueada
        for p in await uow.partidas.de_la_franja(round_id)
        if (bloqueada := await uow.partidas.find_by_id_for_update(p.id))
    ]
    golpes = await uow.golpes_de_partida.de_la_franja(round_id)
    # Por partida y jugador: sus golpes de otra partida no cuentan aquí
    validados: dict[tuple[PartidaId, UserId], int] = {}
    # Jugó si algo lo dice, aunque no se le validara nada (su marcador
    # no vino) o solo anotara a quien marca: retirado, no no presentado
    # De una pasada, por partida: cada una mira solo los suyos (/code-review)
    golpes_de: dict[PartidaId, list[GolpeDePartida]] = {}
    for golpe in golpes:
        suyo = (golpe.partida_id, golpe.user_id)
        if golpe.validado:
            validados[suyo] = validados.get(suyo, 0) + 1
        golpes_de.setdefault(golpe.partida_id, []).append(golpe)
    ahora = salvo_las_tocadas_antes_de
    sin_acabar = [
        p
        for p in partidas
        if not p.estado.acabada()
        and not (ahora is not None and _descansa(p, golpes_de.get(p.id, []), ahora))
    ]
    for partida in sin_acabar:
        jugaron = partida.quienes_jugaron(golpes_de.get(partida.id, []))
        partida.cerrar(
            completas={u for u in partida.user_ids if validados.get((partida.id, u), 0) == HOYOS},
            sin_golpes={u for u in partida.user_ids if u not in jugaron},
        )
    await uow.partidas.guardar(sin_acabar)
    return partidas, sin_acabar


def _descansa(partida: Partida, golpes: list[GolpeDePartida], ahora: datetime) -> bool:
    """Si la partida o alguno de sus golpes se tocó hace menos del margen."""
    return descansa(partida.tocada_el, ahora) or any(
        descansa(golpe.actualizado, ahora) for golpe in golpes
    )
