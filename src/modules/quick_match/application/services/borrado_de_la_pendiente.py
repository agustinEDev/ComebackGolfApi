"""
Borrar una partida sin empezar con sus sitios y sus enlaces (ADR-067, 15 dic 2026): al
«Cancelar» el asistente, y sola a las 24 h de crearse si nadie la empezó.
"""

from uuid import UUID

from src.modules.quick_match.application.ports.enlaces_de_los_huecos_interface import (
    IEnlacesDeLosHuecos,
)
from src.modules.quick_match.application.ports.quick_match_activity_interface import (
    QuickMatchActivityInterface,
)
from src.modules.quick_match.application.services.numero_del_icono import numeros_de_la_partida
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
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


async def borra_la_pendiente(
    uow: QuickMatchUnitOfWorkInterface,
    enlaces: IEnlacesDeLosHuecos,
    buzon: IBuzonDeAvisos,
    actividad: QuickMatchActivityInterface,
    leida: QuickMatch,
) -> QuickMatch | None:
    """
    Con el `uow` abierto y la partida ya leída sin bloquear (`leida`). Antes que la partida,
    el destino y los enlaces de sus huecos (el orden de entrar con ellos); con la partida
    bloqueada, si sigue sin empezar: los de los huecos que aparecieron entre medias, también;
    anula todos (quien abra uno lo verá anulado), olvida lo que la partida dejó en Actividad
    (como el borrado de la papelera), la borra con lo suyo y encola el número de cada jugador
    con cuenta. Devuelve la borrada, o None si ya no estaba o ya empezó (no se toca).

    A quien ya había entrado con su enlace no se le avisa: no hay aviso de «partida
    cancelada» que reutilizar (decisión del 15 dic 2026: no se inventa uno).
    """
    bloqueados = huecos_con_enlace(leida)
    for hueco in bloqueados:
        await enlaces.bloquea_el_del_hueco(leida.id.value, hueco)
    actual = await uow.quick_matches.find_by_id_for_update(QuickMatchId(leida.id.value))
    if actual is None or not actual.status.is_pending():
        return None
    huecos = huecos_con_enlace(actual)
    for hueco in huecos:
        if hueco not in bloqueados:
            # Uno que se preparó entre la lectura y el bloqueo: también su enlace
            await enlaces.bloquea_el_del_hueco(actual.id.value, hueco)
    for hueco in huecos:
        await enlaces.anula_el_del_hueco(actual.id.value, hueco)
    jugadores = [p.user_id for p in actual.participants if p.user_id is not None]
    await actividad.forget(str(actual.id.value), jugadores)
    # Y los avisos al creador de quienes entraron con su enlace (abrirían una que no existe)
    ocuparon = [p.user_id for p in actual.participants if p.claimed_slot and p.user_id]
    await actividad.forget_slot_claims(str(actual.id.value), ocuparon)
    await uow.quick_matches.delete(actual)
    await buzon.encola(numeros_de_la_partida(actual))
    return actual
