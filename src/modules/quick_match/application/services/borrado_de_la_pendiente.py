"""
Borrar una partida sin empezar con sus sitios y sus enlaces (ADR-067, 15 dic 2026): al
«Cancelar» el asistente, y sola a las 24 h de crearse si nadie la empezó.
"""

from collections.abc import Callable
from uuid import UUID

from src.modules.quick_match.application.ports.enlaces_de_los_huecos_interface import (
    IEnlacesDeLosHuecos,
)
from src.modules.quick_match.application.ports.quick_match_activity_interface import (
    QuickMatchActivityInterface,
)
from src.modules.quick_match.application.services.numero_del_icono import numeros_de_la_partida
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    InvalidQuickMatchStatusViolation,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos


def huecos_con_enlace(partida: QuickMatch) -> list[UUID]:
    """Los sitios que pueden tener enlace personal: los libres y los ya ocupados (su hueco)."""
    return [
        p.claimed_slot.slot_id.value if p.claimed_slot is not None else p.participant_id.value
        for p in partida.participants
        if p.claimed_slot is not None or p.is_open_slot
    ]


# Las veces que se vuelve a empezar si aparece un sitio entre la lectura y el bloqueo
INTENTOS = 3


class _HuecoNuevoError(Exception):
    """Con la partida ya bloqueada aparece un sitio cuyo enlace no se bloqueó antes."""


async def borra_la_pendiente(
    uow: QuickMatchUnitOfWorkInterface,
    enlaces: IEnlacesDeLosHuecos,
    buzon: IBuzonDeAvisos,
    actividad: QuickMatchActivityInterface,
    quick_match_id: QuickMatchId,
    se_borra: Callable[[QuickMatch | None], bool],
) -> QuickMatch | None:
    """
    En su propia transacción: lee la partida sin bloquear y pregunta a quien llama si se
    borra (`se_borra`, que también puede lanzar su error). Antes que la partida, el destino y
    los enlaces de sus huecos (el orden de entrar con ellos: nunca el de un enlace con la
    partida ya bloqueada); con la partida bloqueada, si sigue sin empezar, anula esos enlaces
    (quien abra uno lo verá anulado), olvida lo que dejó en Actividad (como la papelera) y los
    avisos de quien entró con su enlace, la borra con lo suyo y encola el número de cada
    jugador con cuenta. Si entre la lectura y el bloqueo aparece un sitio, se deshace y se
    vuelve a empezar (`INTENTOS`). Devuelve la borrada, o None si no se borra, ya no estaba o
    ya empezó (no se toca).

    A quien ya había entrado con su enlace no se le avisa: no hay aviso de «partida
    cancelada» que reutilizar (decisión del 15 dic 2026: no se inventa uno).

    Raises:
        InvalidQuickMatchStatusViolation: Si tras `INTENTOS` siguen apareciendo sitios
    """
    for _ in range(INTENTOS):
        try:
            async with uow:
                return await _borra_una_vez(
                    uow, enlaces, buzon, actividad, quick_match_id, se_borra
                )
        except _HuecoNuevoError:
            continue
    raise InvalidQuickMatchStatusViolation("The quick match keeps changing: try again.")


async def _borra_una_vez(
    uow: QuickMatchUnitOfWorkInterface,
    enlaces: IEnlacesDeLosHuecos,
    buzon: IBuzonDeAvisos,
    actividad: QuickMatchActivityInterface,
    quick_match_id: QuickMatchId,
    se_borra: Callable[[QuickMatch | None], bool],
) -> QuickMatch | None:
    leida = await uow.quick_matches.find_by_id(quick_match_id)
    if not se_borra(leida) or leida is None:
        return None
    bloqueados = huecos_con_enlace(leida)
    for hueco in bloqueados:
        await enlaces.bloquea_el_del_hueco(leida.id.value, hueco)
    actual = await uow.quick_matches.find_by_id_for_update(quick_match_id)
    if actual is None or not actual.status.is_pending():
        return None
    huecos = huecos_con_enlace(actual)
    if set(huecos) - set(bloqueados):
        # Un sitio nuevo: su enlace no se bloquea con la partida ya cogida; se vuelve a empezar
        raise _HuecoNuevoError()
    for hueco in huecos:
        await enlaces.anula_el_del_hueco(actual.id.value, hueco)
    jugadores = [p.user_id for p in actual.participants if p.user_id is not None]
    await actividad.forget(str(actual.id.value), jugadores)
    # Y los avisos al creador de quienes entraron con su enlace, sigan o no (abrirían una
    # partida que no existe)
    await actividad.forget_slot_claims(str(actual.id.value))
    await uow.quick_matches.delete(actual)
    await buzon.encola(numeros_de_la_partida(actual))
    return actual
