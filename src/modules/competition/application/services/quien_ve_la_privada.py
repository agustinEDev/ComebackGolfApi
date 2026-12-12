"""
Quién ve un torneo privado por su id: su ficha y lo que cuelga de ella (decisión del
dueño, 11 dic 2026; ADR-066). Al resto, como si no existiera (404).

Lo ven el organizador, un admin, quien tiene una inscripción aprobada o invitada y quien
tiene una invitación pendiente o en espera, a su cuenta o a su correo verificado. Quien solo
pidió entrar, no (decisión del dueño, 11 dic 2026). Uno público lo ve cualquiera con sesión. Lo jugado (clasificaciones y
partidas) sigue su propia regla, con su llave (`lo_jugado_de_una_privada`).
"""

from datetime import datetime

from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.competition.domain.value_objects.invitacion_pendiente import (
    InvitacionPendiente,
)
from src.modules.competition.domain.value_objects.visibility import Visibility
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

# Las inscripciones que le dejan verlo: aprobada o invitada. Una solicitud, no: quien solo
# la pidió ve lo que enseña el enlace y su «Solicitud enviada» (decisión del dueño)
_VIVAS = frozenset({EnrollmentStatus.APPROVED, EnrollmentStatus.INVITED})


async def la_ve_si_existe(
    uow: CompetitionUnitOfWorkInterface,
    competition: Competition | None,
    quien: UserId,
    *,
    es_admin: bool = False,
    email: str | None = None,
) -> bool:
    """La de las puertas por id: `la_ve`; sin el torneo, `False` (se responde igual)."""
    if competition is None:
        return False
    return await la_ve(uow, competition, quien, es_admin=es_admin, email=email)


async def la_ve(
    uow: CompetitionUnitOfWorkInterface,
    competition: Competition,
    quien: UserId,
    *,
    es_admin: bool = False,
    email: str | None = None,
    su_inscripcion: Enrollment | None = None,
    inscripcion_leida: bool = False,
    invitacion: InvitacionPendiente | None = None,
) -> bool:
    """
    Con el `uow` abierto y la competición ya leída. `email`, su correo solo si lo ha
    verificado: sin verificar, una invitación a esa dirección no es suya (F-07).

    Lo que quien llama ya haya leído no se vuelve a pedir: su inscripción
    (`su_inscripcion`, con `inscripcion_leida`) y su invitación pendiente (`invitacion`);
    sin ella, se miran las vivas y en espera.

    Si el organizador le quitó o rechazó (`removed_at`), solo cuenta una invitación de
    después: la de antes no le abre la puerta (11 dic 2026).
    """
    if competition.visibility is Visibility.PUBLIC or es_admin or competition.is_creator(quien):
        return True
    if not inscripcion_leida:
        su_inscripcion = await uow.enrollments.find_by_user_and_competition(quien, competition.id)
    if su_inscripcion is not None and su_inscripcion.status in _VIVAS:
        return True
    quitado_en = su_inscripcion.removed_at if su_inscripcion is not None else None
    if invitacion is not None and posterior(invitacion.created_at, quitado_en):
        return True
    # Una consulta por esta competición, no las de todas las suyas
    return await uow.invitations.tiene_invitacion_viva(
        quien, email, competition.id, ahora_utc_sin_zona(), creada_despues_de=quitado_en
    )


def posterior(creada: datetime | None, quitado_en: datetime | None) -> bool:
    """Si una invitación cuenta: sin baja del organizador, sí; con ella, si es de después."""
    return quitado_en is None or (creada is not None and creada > quitado_en)
