"""
Si el enlace de invitación deja entrar en un torneo (ADR-066): una sola regla para lo que
enseña la ficha (`state`) y para lo que decide la entrada.

Abierta: inscripciones abiertas (ACTIVE), dentro de su plazo, sin equipos formados (el
enlace no los deshace, a diferencia de una invitación, B3) y sin la sala del draft abierta.

Una invitación personal (ADR-067) se acepta con las reglas de una invitación: con los equipos
formados, abierta si aún se pueden deshacer (sin partidos); con el draft abierto, cerrada
(`abierta_a_la_invitacion`).
"""

from src.modules.competition.application.services.equipos_formados import tiene_equipos_formados
from src.modules.competition.application.services.plazo_de_inscripcion import PlazoDeInscripcion
from src.modules.competition.application.services.team_assignment_writer import (
    TeamAssignmentWriter,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.draft_status import DraftStatus


async def abierta_al_enlace(
    uow: CompetitionUnitOfWorkInterface,
    plazo: PlazoDeInscripcion | None,
    competition: Competition,
) -> bool:
    """Con el uow abierto. El plazo, si lo hay (fuera de la API puede no haberlo)."""
    if competition.status is not CompetitionStatus.ACTIVE:
        return False
    if plazo is not None and await plazo.vencido(competition):
        return False
    if await tiene_equipos_formados(uow, competition.id):
        return False
    sala = await uow.drafts.find_by_competition(competition.id)
    return sala is None or sala.status is DraftStatus.COMPLETED


async def abierta_a_la_invitacion(
    uow: CompetitionUnitOfWorkInterface,
    plazo: PlazoDeInscripcion | None,
    competition: Competition,
) -> bool:
    """
    Con el uow abierto, sin tocar nada: si una invitación personal se podría aceptar ahora
    (ADR-067), con las reglas de aceptar una invitación (`reiniciar_para_que_entre`).
    """
    if competition.status is not CompetitionStatus.ACTIVE:
        return False
    if plazo is not None and await plazo.vencido(competition):
        return False
    sala = await uow.drafts.find_by_competition(competition.id)
    if sala is not None and sala.status is not DraftStatus.COMPLETED:
        return False
    if await tiene_equipos_formados(uow, competition.id):
        return await TeamAssignmentWriter.deshacible(uow, competition) is not None
    return True
