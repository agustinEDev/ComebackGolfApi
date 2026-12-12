"""
Quién ve un torneo privado por su id: su ficha y lo que cuelga de ella (decisión del
dueño, 11 dic 2026; ADR-066). Al resto, como si no existiera (404).

Lo ven el organizador, un admin, quien tiene una inscripción aprobada o invitada y quien
tiene una invitación pendiente o en espera (de después de una baja, si la hubo), a su cuenta
o a su correo verificado. Quien solo pidió entrar, no: ve lo de su tarjeta «Solicitud
enviada» (decisión del dueño, 11 dic 2026). Uno público lo ve cualquiera con sesión. Lo
jugado (clasificaciones y partidas) sigue su propia regla, con su llave
(`lo_jugado_de_una_privada`).

Una sola decisión (`_vista`) para la ficha (`la_ve`), el resumen (`la_ve_o_la_pidio`) y los
listados (`en_lote`).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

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


class Vista(Enum):
    """Lo que ve de un privado quien mira."""

    # Todo: la ficha, la tarjeta entera, el resumen entero
    ENTERA = "ENTERA"
    # Solo pidió entrar: su tarjeta «Solicitud enviada» y el resumen con nombre y fechas
    SOLICITUD = "SOLICITUD"
    # Nada: el 404, fuera del listado, el resumen mínimo
    NADA = "NADA"


def _de_dentro(competition: Competition, quien: UserId | None, es_admin: bool) -> bool:
    """Público, admin u organizador: sin leer nada más."""
    return (
        competition.visibility is Visibility.PUBLIC
        or es_admin
        or (quien is not None and competition.is_creator(quien))
    )


def _vista(suya: Enrollment | None, invitado: bool) -> Vista:
    """La decisión, para quien no es de dentro: su inscripción y si tiene invitación viva."""
    if (suya is not None and suya.status in _VIVAS) or invitado:
        return Vista.ENTERA
    if suya is not None and suya.status is EnrollmentStatus.REQUESTED:
        return Vista.SOLICITUD
    return Vista.NADA


async def que_ve(
    uow: CompetitionUnitOfWorkInterface,
    competition: Competition,
    quien: UserId,
    *,
    es_admin: bool = False,
    email: str | None = None,
    su_inscripcion: Enrollment | None = None,
    inscripcion_leida: bool = False,
    invitacion: InvitacionPendiente | None = None,
) -> Vista:
    """
    Con el `uow` abierto y la competición ya leída. `email`, su correo solo si lo ha
    verificado: sin verificar, una invitación a esa dirección no es suya (F-07).

    Lo que quien llama ya haya leído no se vuelve a pedir: su inscripción
    (`su_inscripcion`, con `inscripcion_leida`) y su invitación pendiente (`invitacion`,
    que el repositorio ya da sin las anteriores a una baja); sin ella, se miran las vivas y
    en espera, también sin las anteriores a una baja.
    """
    if _de_dentro(competition, quien, es_admin):
        return Vista.ENTERA
    if not inscripcion_leida:
        su_inscripcion = await uow.enrollments.find_by_user_and_competition(quien, competition.id)
    if _vista(su_inscripcion, invitacion is not None) is Vista.ENTERA:
        return Vista.ENTERA
    # Una consulta por esta competición, no las de todas las suyas
    invitado = await uow.invitations.tiene_invitacion_viva(
        quien, email, competition.id, ahora_utc_sin_zona()
    )
    return _vista(su_inscripcion, invitado)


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
    """La ficha y lo que cuelga de ella: solo con la vista entera (`que_ve`)."""
    vista = await que_ve(
        uow,
        competition,
        quien,
        es_admin=es_admin,
        email=email,
        su_inscripcion=su_inscripcion,
        inscripcion_leida=inscripcion_leida,
        invitacion=invitacion,
    )
    return vista is Vista.ENTERA


async def la_ve_o_la_pidio(
    uow: CompetitionUnitOfWorkInterface,
    competition: Competition,
    quien: UserId,
    *,
    es_admin: bool = False,
    email: str | None = None,
) -> bool:
    """El resumen público entero: la vista entera o su solicitud (`que_ve`), como su tarjeta."""
    return await que_ve(uow, competition, quien, es_admin=es_admin, email=email) is not Vista.NADA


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


def posterior(creada: datetime | None, quitado_en: datetime | None) -> bool:
    """Si una invitación cuenta: sin baja del organizador, sí; con ella, si es de después."""
    return quitado_en is None or (creada is not None and creada > quitado_en)


@dataclass(frozen=True)
class EnLote:
    """
    Lo que ve de cada competición de un listado quien mira: `enteras`, las de vista entera;
    `solicitudes`, los privados en los que solo tiene su solicitud, con ella (para retirarla).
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
    La misma decisión que `que_ve` para un listado, con el `uow` abierto: dos consultas por
    quien mira (sus inscripciones y sus invitaciones vivas, sin las anteriores a una baja),
    no dos por competición. Sin saber quién mira, solo lo público.
    """
    enteras = {c.id for c in competitions if _de_dentro(c, quien, es_admin)}
    privadas = [c for c in competitions if c.id not in enteras]
    if not privadas or quien is None:
        return EnLote(frozenset(enteras))
    suyas = {e.competition_id: e for e in await uow.enrollments.find_by_user(quien)}
    invitadas = await uow.invitations.competiciones_con_invitacion_pendiente(
        quien, email, ahora_utc_sin_zona()
    )
    solicitudes: dict[CompetitionId, Enrollment] = {}
    for competition in privadas:
        suya = suyas.get(competition.id)
        vista = _vista(suya, competition.id in invitadas)
        if vista is Vista.ENTERA:
            enteras.add(competition.id)
        elif vista is Vista.SOLICITUD and suya is not None:
            solicitudes[competition.id] = suya
    return EnLote(frozenset(enteras), solicitudes)
