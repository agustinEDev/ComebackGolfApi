"""
Entrar ya aprobado en una competición: lo común de aceptar una invitación y de entrar con
el enlace de invitación de WhatsApp (ADR-066), que sigue sus mismas reglas.

Todo con la competición ya bloqueada (`find_by_id_for_update`) y en la transacción de
quien entra, en este orden:

1. `exigir_que_puede_entrar`: abierta (ACTIVE), dentro del plazo (C2), con género (#710)
   y, en un Stableford o un Medal, con hándicap (#251).
2. `hacer_sitio`: que quede plaza (sin franjas, el máximo de jugadores) y, con los equipos
   formados y sin partidos, deshacerlos (B3); con el draft abierto, no se entra.
3. `inscribir_aprobado`: su solicitud pendiente se aprueba; si no, su inscripción cerrada
   se reutiliza o se crea una (release social 2).
"""

from uuid import UUID

from src.modules.competition.application.services.correo_del_invitado import (
    correo_del_invitado,
)
from src.modules.competition.application.services.cupo_de_la_competicion import exigir_sitio
from src.modules.competition.application.services.equipos_formados import (
    reiniciar_para_que_entre,
)
from src.modules.competition.application.services.genero_obligatorio import exigir_genero
from src.modules.competition.application.services.handicap_obligatorio import exigir_handicap
from src.modules.competition.application.services.inscripcion_que_vuelve import (
    guardar_la_inscripcion,
)
from src.modules.competition.application.services.plazo_de_inscripcion import (
    PlazoDeInscripcion,
    exigir_el_plazo,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.exceptions.competition_violations import (
    InvalidInvitationStatusViolation,
    InvitationExpiredViolation,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.services.competition_policy import CompetitionPolicy
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


async def exigir_que_puede_entrar(
    usuarios: UserRepositoryInterface,
    plazo: PlazoDeInscripcion | None,
    competition: Competition,
    user_id: UserId,
) -> None:
    """
    Raises:
        InvitationCompetitionStatusViolation: Si no está abierta (cerrada o en juego, #710)
        EnrollmentDeadlinePassedError: Si pasó su plazo, aunque siga abierta (C2)
        GenderRequiredError: Si quien entra no tiene género (#710)
        HandicapRequiredError: Si es un Stableford o un Medal y no tiene hándicap (#251)
    """
    CompetitionPolicy.can_accept_invitation(competition.status)
    await exigir_el_plazo(plazo, competition)
    await exigir_genero(usuarios, user_id, es_quien_se_apunta=True)
    await exigir_handicap(usuarios, competition, user_id, es_quien_se_apunta=True)


async def hacer_sitio(
    uow: CompetitionUnitOfWorkInterface, competition: Competition
) -> tuple[int, bool]:
    """
    Lo último antes de entrar: si algo anterior lo impide, los equipos siguen como estaban.

    Returns:
        Las aprobadas antes de entrar y si se deshicieron los equipos formados (B3)

    Raises:
        CompetitionFullViolation: Si manda el máximo y está lleno
        DraftInProgressError: Con la sala de draft abierta
        TeamsFormedError: Con los equipos formados y partidos ya hechos
    """
    aprobadas = await exigir_sitio(uow, competition)
    deshechos = await reiniciar_para_que_entre(uow, competition)
    return aprobadas, deshechos


async def inscribir_aprobado(
    uow: CompetitionUnitOfWorkInterface,
    competition: Competition,
    user_id: UserId,
    existente: Enrollment | None,
    pendiente: Enrollment | None,
    joined_via_link_id: UUID | None = None,
    *,
    readmite: bool = False,
) -> Enrollment:
    """
    Le inscribe aprobado: su inscripción pendiente (`pendiente`) se aprueba; si no, con su
    inscripción cerrada (`existente`) o una nueva. Con `joined_via_link_id`, recuerda que
    entró por ese enlace (ADR-066). Con `readmite` (le invitó el organizador), se borra la
    marca de que el organizador le había quitado.
    """
    if pendiente is not None:
        pendiente.approve(via_link=joined_via_link_id)
        if readmite:
            pendiente.readmitida_por_el_organizador()
        await uow.enrollments.update(pendiente)
        return pendiente
    inscripcion = await guardar_la_inscripcion(
        uow,
        existente,
        aprobada=True,
        competition_id=competition.id,
        user_id=user_id,
        joined_via_link_id=joined_via_link_id,
    )
    if readmite and inscripcion.removed_by_organizer:
        inscripcion.readmitida_por_el_organizador()
        await uow.enrollments.update(inscripcion)
    return inscripcion


async def su_correo_verificado(usuarios: UserRepositoryInterface, user_id: UserId) -> str | None:
    """Su correo, si lo ha verificado: solo así casa invitaciones a un correo (F-07)."""
    usuario = await usuarios.find_by_id(user_id)
    if usuario is None or not usuario.email:
        return None
    return correo_del_invitado(str(usuario.email.value), usuario.email_verified)


async def aceptar_su_invitacion(
    uow: CompetitionUnitOfWorkInterface,
    usuarios: UserRepositoryInterface,
    competition: Competition,
    user_id: UserId,
) -> Invitation | None:
    """
    La invitación pendiente que tenía a esa competición queda aceptada al entrar por otra
    vía (D14). Por su correo, solo si lo ha verificado (F-07). Devuelve la aceptada, o None.
    """
    correo = await su_correo_verificado(usuarios, user_id)
    pendiente = await uow.invitations.pendiente_de(
        user_id, correo, competition.id, ahora_utc_sin_zona()
    )
    if pendiente is None:
        return None
    invitacion = await uow.invitations.find_by_id_for_update(pendiente.id)
    if invitacion is None:
        return None
    try:
        invitacion.accept()
    except (InvitationExpiredViolation, InvalidInvitationStatusViolation):
        # Caducó entre leerla y aceptarla: entra igual, sin ella (code-review)
        return None
    await uow.invitations.update(invitacion)
    return invitacion
