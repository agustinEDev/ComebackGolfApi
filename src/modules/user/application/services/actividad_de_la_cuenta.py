"""
Qué impide borrar una cuenta todavía, y lo que se limpia después de borrarla.

Una sola regla para los dos caminos del borrado (2 dic 2026, ADR-059): el del
administrador (AdminDeleteUserUseCase) y el del propio usuario (DeleteOwnAccountUseCase).
Borrar es anonimizar, y solo se rechaza mientras la cuenta esté en algo que sigue en juego.
Lo ya terminado (torneos y partidas acabados o cancelados, golpes, campos pedidos) no lo
impide: se queda a nombre de «Jugador eliminado».
"""

import logging
from datetime import UTC
from typing import Protocol

from src.modules.competition.application.services.numero_del_icono import (
    los_que_organizan,
    numeros_de,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.user.application.exceptions import AccountInActiveCompetitionError
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.value_objects.account_blocker import (
    AccountBlocker,
    BlockerRole,
    BlockerType,
)
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


class QuickMatchPurge(Protocol):
    """Lo que el borrado necesita de las partidas rapidas tras borrar una cuenta."""

    async def execute(self, gone_player_id: str) -> int: ...


# El papel que se dice cuando tiene varios en el mismo torneo: el primero de la lista
PRIORIDAD_DE_LOS_PAPELES = (
    BlockerRole.ORGANIZER,
    BlockerRole.CAPTAIN,
    BlockerRole.VICE_CAPTAIN,
    BlockerRole.PAIRED,
    BlockerRole.ENROLLED,
    BlockerRole.INVITED,
)

# El papel de cada inscripción que no es final y retiene (revisión del 2 dic 2026). Una
# solicitud pendiente ya no: se retira sola al borrar (decisión del dueño, 11 dic 2026)
_PAPEL_DE_LA_INSCRIPCION = {
    EnrollmentStatus.APPROVED: BlockerRole.ENROLLED,
    EnrollmentStatus.INVITED: BlockerRole.INVITED,
}


class ActividadDeLaCuenta:
    """
    Lo que impide borrar una cuenta: lo que sigue en juego con ella dentro.

    En un torneo sin terminar ni cancelar (COMPLETED/CANCELLED):
    - Una inscripción aprobada (enrolled) o con la invitación sin responder (invited). Una
      pedida (REQUESTED) no: se retira sola al borrar (`retira_sus_solicitudes`).
    - Lo creó, o es capitán o subcapitán de un equipo.
    - Sale en un partido (cubierto por la inscripción en la práctica; por si acaso).

    Un torneo sale una vez, con el papel más alto que tenga en él.

    En una partida rápida sin terminar ni cancelar: la creó o juega en ella con su cuenta.
    """

    def __init__(
        self,
        competition_uow: CompetitionUnitOfWorkInterface,
        quick_match_uow: QuickMatchUnitOfWorkInterface,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._competition_uow = competition_uow
        self._quick_match_uow = quick_match_uow
        # El número de quien organiza, al retirarle una solicitud (ADR-063)
        self._buzon = buzon

    async def lo_que_la_retiene(self, user_id: UserId) -> list[AccountBlocker]:
        """
        Lo que la retiene (vacía si se puede borrar), leído dentro de la transacción que
        ya tiene abierta quien llama, sin abrir ni cerrar ninguna: con la fila del usuario
        bloqueada, decidir no se basa en una foto vieja.

        Cuenta con que las unidades de trabajo comparten la sesión de la petición, como
        las monta la composition root: entrar en una aquí confirmaría la transacción y
        soltaría el bloqueo.
        """
        return [
            *await self._de_competiciones(user_id),
            *await self._de_partidas_rapidas(user_id),
        ]

    async def _de_competiciones(self, user_id: UserId) -> list[AccountBlocker]:
        uow = self._competition_uow
        papeles: dict[CompetitionId, list[BlockerRole]] = {}
        competiciones: dict[CompetitionId, Competition] = {}

        for competicion in await uow.competitions.find_unfinished_run_by(user_id):
            competiciones[competicion.id] = competicion
            papeles.setdefault(competicion.id, []).extend(_papeles_al_mando(competicion, user_id))
        abiertas = await uow.enrollments.find_open_enrollments_in_unfinished_competitions(user_id)
        for competition_id, estado in abiertas:
            if estado in _PAPEL_DE_LA_INSCRIPCION:
                papeles.setdefault(competition_id, []).append(_PAPEL_DE_LA_INSCRIPCION[estado])
        for competition_id in await uow.matches.find_unfinished_competitions_with_player(user_id):
            papeles.setdefault(competition_id, []).append(BlockerRole.PAIRED)

        faltan = [cid for cid in papeles if cid not in competiciones]
        for competicion in await uow.competitions.find_by_ids(faltan):
            competiciones[competicion.id] = competicion

        return [
            AccountBlocker(
                type=BlockerType.COMPETITION,
                id=str(competition_id.value),
                name=_nombre(competiciones.get(competition_id)),
                # Una entrada por torneo, con su papel más alto (el organizador también
                # está inscrito al crearlo: CI del 2 dic 2026)
                role=min(de_esta, key=PRIORIDAD_DE_LOS_PAPELES.index),
            )
            for competition_id, de_esta in papeles.items()
        ]

    async def retira_sus_solicitudes(self, user_id: UserId) -> int:
        """
        Sus solicitudes pendientes (REQUESTED) en torneos sin terminar ni cancelar, retiradas
        (CANCELLED, como si las retirara él): al borrar la cuenta no la retienen. En la
        transacción abierta de quien llama, sin abrir ni cerrar ninguna. Cada una, releída con
        su fila bloqueada, como al aprobarla: una aprobación a la vez espera o ya se ve; una
        cerrada mientras (rechazada, cancelada) se salta. El número de quien organiza,
        encolado (una solicitud menos). Devuelve cuántas.

        Todo en un punto de vuelta (`savepoint`): si una pasó a aprobada o invitada y ahora
        la retiene, se deshace lo retirado y sus números, y quien llama decide qué confirma
        (el borrado por Apple confirma igual la desvinculación y su marca de pendiente).

        Raises:
            AccountInActiveCompetitionError: Si al terminar algo la retiene (lo que la
                retiene, mirado otra vez); nada de esto queda hecho
        """
        uow = self._competition_uow
        async with uow.savepoint():
            abiertas = await uow.enrollments.find_open_enrollments_in_unfinished_competitions(
                user_id
            )
            retiradas: list[CompetitionId] = []
            cambio = False
            for competition_id, estado in abiertas:
                # Lo que la retiene ya se miró: una aprobada o invitada aquí es de después
                if estado is not EnrollmentStatus.REQUESTED:
                    cambio = True
                    continue
                vista = await uow.enrollments.find_by_user_and_competition(user_id, competition_id)
                solicitud = (
                    await uow.enrollments.find_by_id_for_update(vista.id)
                    if vista is not None
                    else None
                )
                if solicitud is None or solicitud.status.is_final():
                    # La rechazaron o la cancelaron mientras: ya no la retiene, se salta
                    continue
                if solicitud.status is not EnrollmentStatus.REQUESTED:
                    # La aprobaron o la invitaron mientras: eso sí la retiene
                    cambio = True
                    continue
                solicitud.cancel()
                await uow.enrollments.update(solicitud)
                retiradas.append(competition_id)
            if cambio and (retenida := await self.lo_que_la_retiene(user_id)):
                raise AccountInActiveCompetitionError(retenida)
            # Sus competiciones, en una sola lectura, para los números de quien organiza
            organizan: set[UserId] = set()
            for competicion in await uow.competitions.find_by_ids(retiradas):
                organizan |= los_que_organizan(competicion)
            if organizan:
                await self._buzon.encola(numeros_de(organizan))
        return len(retiradas)

    async def _de_partidas_rapidas(self, user_id: UserId) -> list[AccountBlocker]:
        partidas = await self._quick_match_uow.quick_matches.find_unfinished_with_user(user_id)
        return [
            AccountBlocker(
                type=BlockerType.QUICK_MATCH,
                id=str(partida.id.value),
                # Cuándo se juega, con su zona (se guarda en UTC sin zona): la app lo
                # pinta en la de quien mira. Nunca los nombres de los demás jugadores
                name=partida.played_at.replace(tzinfo=UTC).isoformat(),
                role=BlockerRole.CREATOR if partida.creator_id == user_id else BlockerRole.PLAYER,
            )
            for partida in partidas
        ]


def _papeles_al_mando(competicion: Competition, user_id: UserId) -> list[BlockerRole]:
    """Organizador, capitán o subcapitán (puede ser varios a la vez)."""
    papeles: list[BlockerRole] = []
    if competicion.creator_id == user_id:
        papeles.append(BlockerRole.ORGANIZER)
    ryder_cup = competicion.ryder_cup
    if ryder_cup is not None:
        if user_id in (ryder_cup.team_a_captain_id, ryder_cup.team_b_captain_id):
            papeles.append(BlockerRole.CAPTAIN)
        if user_id in (ryder_cup.team_a_vice_captain_id, ryder_cup.team_b_vice_captain_id):
            papeles.append(BlockerRole.VICE_CAPTAIN)
    return papeles


def _nombre(competicion: Competition | None) -> str:
    """El nombre del torneo; vacío si no se encuentra (no debería pasar)."""
    return str(competicion.name.value) if competicion is not None else ""


async def purga_sus_partidas_rapidas(purge: QuickMatchPurge | None, user_id: UserId) -> None:
    """
    Una partida rapida se borra de verdad cuando la han tirado todos los que siguen
    teniendo cuenta ACTIVA. Con esta ya anonimizada (inactiva), puede haber partidas suyas
    que los demas tenian en la papelera y el no: ahora cumplen la regla, y como nadie las
    ve, nadie volveria a pulsar la papelera (26 nov 2026).

    Despues de la transaccion y con fallo seguro: lo que no se pueda limpiar se queda
    como estaba.
    """
    if purge is None:
        return
    try:
        await purge.execute(str(user_id))
    except Exception as error:
        logger.error(
            "Could not purge the trashed quick matches of a deleted account: %s",
            type(error).__name__,
        )
