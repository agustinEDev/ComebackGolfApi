"""Las reglas de aprobar una inscripción: a mano o, por el enlace, solas (ADR-066)."""

from dataclasses import dataclass, field

from src.modules.competition.application.exceptions import CompetitionFullError
from src.modules.competition.application.services.cupo_de_la_competicion import (
    al_entrar_uno,
    exigir_sitio,
)
from src.modules.competition.application.services.equipos_formados import (
    reiniciar_para_que_entre,
)
from src.modules.competition.application.services.genero_obligatorio import exigir_genero
from src.modules.competition.application.services.handicap_obligatorio import exigir_handicap
from src.modules.competition.application.services.invitaciones_al_cerrar import AlLlenarse
from src.modules.competition.application.services.plazo_de_inscripcion import (
    PlazoDeInscripcion,
    exigir_el_plazo,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment, EnrollmentStateError
from src.modules.competition.domain.exceptions.competition_violations import (
    CompetitionFullViolation,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)


@dataclass(frozen=True)
class Aprobada:
    """Lo que deja aprobarla: invitaciones sin plaza al llenarse y si se deshicieron equipos."""

    sin_plaza: AlLlenarse = field(default_factory=AlLlenarse)
    deshechos: bool = False


async def aprobar_la_inscripcion(
    uow: CompetitionUnitOfWorkInterface,
    usuarios: UserRepositoryInterface,
    plazo: PlazoDeInscripcion | None,
    competition: Competition,
    enrollment: Enrollment,
) -> Aprobada:
    """
    Aprueba una inscripción, con la competición ya bloqueada, sin guardarla.

    Raises:
        EnrollmentDeadlinePassedError: Pasado el plazo no entra nadie (C2)
        CompetitionFullError: Sin sitio (con franjas, el de sus plazas)
        EnrollmentStateError: Stableford o Medal con las inscripciones cerradas (#251)
        GenderRequiredError, HandicapRequiredError: Le falta perfil (#710)
        DraftInProgressError, TeamsFormedError: Equipos que no se pueden reiniciar
    """
    await exigir_el_plazo(plazo, competition)
    try:
        aprobadas = await exigir_sitio(uow, competition)
    except CompetitionFullViolation as e:
        raise CompetitionFullError(
            f"La competición está completa: {competition.max_players} plazas ocupadas."
        ) from e
    # En un Stableford o un Medal, con las inscripciones cerradas ya no entra nadie:
    # su hándicap y su categoría están fijados (#251)
    if competition.stroke_play is not None and not competition.status.allows_modifications():
        raise EnrollmentStateError(
            "Las inscripciones están cerradas: para que entre, reábrelas, "
            "apruébala y vuelve a cerrarlas."
        )
    await exigir_genero(usuarios, enrollment.user_id, es_quien_se_apunta=False)
    await exigir_handicap(
        usuarios,
        competition,
        enrollment.user_id,
        es_quien_se_apunta=False,
        personalizado=enrollment.custom_handicap,
    )
    # Entra con los equipos formados y sin partidos: se reinician, como al quitar a
    # alguien (27 oct 2026); con partidos, no entra (30 oct)
    deshechos = await reiniciar_para_que_entre(uow, competition)
    enrollment.approve()
    # Aprobarla le readmite, si le había quitado o rechazado antes (ADR-066)
    enrollment.readmitida_por_el_organizador()
    # Si era la última plaza, las invitaciones pendientes se quedan sin ella ya (BE #359)
    return Aprobada(await al_entrar_uno(uow, competition, aprobadas), deshechos)
