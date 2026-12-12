"""
Quién ve un torneo privado por su id: su ficha y lo que cuelga de ella (decisión del
dueño, 11 dic 2026; ADR-066). Al resto, como si no existiera (404).

Lo ven el organizador, un admin, quien tiene una inscripción aprobada o invitada y quien
tiene una invitación pendiente o en espera, a su cuenta o a su correo verificado. Quien solo
pidió entrar, no (decisión del dueño, 11 dic 2026). Uno público lo ve cualquiera con sesión. Lo jugado (clasificaciones y
partidas) sigue su propia regla, con su llave (`lo_jugado_de_una_privada`).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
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


@dataclass(frozen=True)
class EnLote:
    """
    Lo que ve de cada competición de un listado quien mira. `enteras`, las que ve por la
    regla de `la_ve`; `solicitudes`, los privados en los que solo tiene su solicitud
    (REQUESTED): salen como tarjeta «Solicitud enviada», con lo de la vista previa del
    enlace y su inscripción para retirarla (decisión del dueño, 11 dic 2026). El resto, no.
    """

    enteras: frozenset[CompetitionId] = frozenset()
    solicitudes: dict[CompetitionId, Enrollment] = field(default_factory=dict)

    def sale(self, competition: Competition) -> bool:
        """Si sale en el listado, entera o como solicitud."""
        return competition.id in self.enteras or competition.id in self.solicitudes


async def en_lote(
    uow: CompetitionUnitOfWorkInterface,
    competitions: Sequence[Competition],
    quien: UserId | None,
    *,
    es_admin: bool = False,
    email: str | None = None,
) -> EnLote:
    """
    La regla de `la_ve` para un listado, con el `uow` abierto: dos consultas por quien mira
    (sus inscripciones y sus invitaciones vivas), no dos por competición. Sin saber quién
    mira, solo lo público. Las mismas diferencias que `la_ve`: una invitación de antes de
    que el organizador le quitara o rechazara no cuenta.
    """
    if es_admin:
        return EnLote(frozenset(c.id for c in competitions))
    enteras = {
        c.id
        for c in competitions
        if c.visibility is Visibility.PUBLIC or (quien is not None and c.is_creator(quien))
    }
    privadas = [c for c in competitions if c.id not in enteras]
    if not privadas or quien is None:
        return EnLote(frozenset(enteras))
    suyas = {e.competition_id: e for e in await uow.enrollments.find_by_user(quien)}
    invitaciones = await uow.invitations.vivas_por_competicion(quien, email, ahora_utc_sin_zona())
    solicitudes: dict[CompetitionId, Enrollment] = {}
    for competition in privadas:
        suya = suyas.get(competition.id)
        if (suya is not None and suya.status in _VIVAS) or (
            competition.id in invitaciones
            and posterior(
                invitaciones[competition.id], suya.removed_at if suya is not None else None
            )
        ):
            enteras.add(competition.id)
        elif suya is not None and suya.status is EnrollmentStatus.REQUESTED:
            solicitudes[competition.id] = suya
    return EnLote(frozenset(enteras), solicitudes)


class CompeticionesListadas(list[Competition]):
    """
    Las competiciones de un listado, ya con la regla aplicada, y las solicitudes de quien
    mira en las que solo tiene eso (`solicitudes`): la vista las pinta reducidas sin volver
    a calcular la regla (ADR-066). Es una lista: quien solo quiere las competiciones la usa
    como tal.
    """

    def __init__(
        self,
        competiciones: Sequence[Competition] = (),
        solicitudes: dict[CompetitionId, Enrollment] | None = None,
    ):
        super().__init__(competiciones)
        dentro = {c.id for c in self}
        self.solicitudes: dict[CompetitionId, Enrollment] = {
            k: v for k, v in (solicitudes or {}).items() if k in dentro
        }

    def con(self, competiciones: Sequence[Competition]) -> "CompeticionesListadas":
        """Otra selección de estas (filtrada u ordenada), con sus solicitudes."""
        return CompeticionesListadas(competiciones, self.solicitudes)
