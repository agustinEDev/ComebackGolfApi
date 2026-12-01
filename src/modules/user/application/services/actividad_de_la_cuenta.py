"""
Qué impide borrar una cuenta, y lo que se limpia después de borrarla.

Una sola regla para los dos caminos del borrado (1 dic 2026): el del administrador
(AdminDeleteUserUseCase) y el del propio usuario (DeleteOwnAccountUseCase). Si una
cuenta tiene actividad de la que dependen otros, no se borra: el administrador ve el
409 y la desactiva; el usuario queda desactivado y el resto se suprime a mano.
"""

import logging
from typing import Protocol

from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


class QuickMatchPurge(Protocol):
    """Lo que el borrado necesita de las partidas rapidas tras borrar una cuenta."""

    async def execute(self, gone_player_id: str) -> int: ...


class ActividadDeLaCuenta:
    """
    Los motivos por los que una cuenta no se puede borrar del todo.

    - Ha creado alguna competicion (competitions.creator_id es ON DELETE CASCADE:
      borraria el torneo entero para todos sus participantes).
    - Ha creado alguna partida rapida (mismo motivo, quick_matches.creator_id CASCADE).
    - Ha solicitado algun campo de golf (golf_courses.creator_id sin ON DELETE: fallaria).
    - Tiene algun hole score registrado (hole_scores.player_user_id sin ON DELETE: la
      base tambien lo impide, porque borrarlos falsearia el resultado del partido para
      sus rivales; migracion e7b9d1f3a5c2).
    - Capitanea una sala de draft viva, o esta en algun grupo de salida (RESTRICT, #251).
    - Esta inscrito (aprobado) en una competicion sin terminar ni cancelar, o sale en
      algun partido: aunque aun no haya golpes, quedaria un hueco en los equipos o un
      emparejamiento con un jugador que no existe (1 dic 2026).

    Las invitaciones NO bloquean: ambas FKs de `invitations` hacia `users` son
    ON DELETE CASCADE (migracion c7d1e4f8a2b6).
    """

    def __init__(
        self,
        competition_uow: CompetitionUnitOfWorkInterface,
        quick_match_uow: QuickMatchUnitOfWorkInterface,
        golf_course_uow: GolfCourseUnitOfWorkInterface,
    ):
        self._competition_uow = competition_uow
        self._quick_match_uow = quick_match_uow
        self._golf_course_uow = golf_course_uow

    async def motivos(self, user_id: UserId) -> list[str]:
        """
        Los motivos, en inglés y sin datos personales; vacía si se puede borrar. Abre y
        cierra la transacción de cada unidad de trabajo (el borrado del administrador).
        """
        async with self._competition_uow:
            reasons = await self._de_competiciones(user_id)
        async with self._quick_match_uow:
            reasons += await self._de_partidas_rapidas(user_id)
        async with self._golf_course_uow:
            reasons += await self._de_campos(user_id)
        return reasons

    async def motivos_en_la_transaccion_abierta(self, user_id: UserId) -> list[str]:
        """
        Los mismos motivos, leídos dentro de la transacción que ya tiene abierta quien
        llama, sin abrir ni cerrar ninguna: con la fila del usuario bloqueada, decidir
        borrar o desactivar no se basa en una foto vieja (borrado propio, 1 dic 2026).

        Cuenta con que las unidades de trabajo comparten la sesión de la petición, como
        las monta la composition root: entrar en una aquí confirmaría la transacción y
        soltaría el bloqueo.
        """
        return [
            *await self._de_competiciones(user_id),
            *await self._de_partidas_rapidas(user_id),
            *await self._de_campos(user_id),
        ]

    async def _de_competiciones(self, user_id: UserId) -> list[str]:
        reasons: list[str] = []
        competitions = self._competition_uow
        competitions_created = await competitions.competitions.count_by_creator(user_id)
        if competitions_created > 0:
            reasons.append(f"has created {competitions_created} competition(s)")

        if await competitions.hole_scores.exists_by_player(user_id):
            reasons.append("has recorded hole scores in one or more matches")

        # Una sala de draft sin capitan no existe: se dice aqui, que si no
        # el borrado se estrella contra la clave ajena y sale un 500
        if await competitions.drafts.exists_by_captain(user_id):
            reasons.append("is a captain in a live draft room")

        # Lo jugado en stroke play no se borra: la clave ajena es RESTRICT (#251)
        if await competitions.partidas.existe_con_jugador(user_id):
            reasons.append("is in one or more tee groups")

        # Sin golpes todavía, pero con su sitio en un torneo vivo o en un partido:
        # borrarle dejaría un hueco en los equipos o un emparejamiento con un jugador
        # que no existe (revisión del 1 dic 2026, ADR-059)
        if await competitions.enrollments.exists_approved_in_unfinished_competition(user_id):
            reasons.append("is enrolled in a competition that is not finished")
        if await competitions.matches.exists_with_player(user_id):
            reasons.append("is paired in one or more matches")
        return reasons

    async def _de_partidas_rapidas(self, user_id: UserId) -> list[str]:
        if await self._quick_match_uow.quick_matches.exists_created_by(user_id):
            return ["has created one or more quick matches"]
        return []

    async def _de_campos(self, user_id: UserId) -> list[str]:
        golf_courses_requested = await self._golf_course_uow.golf_courses.count_by_creator(user_id)
        if golf_courses_requested > 0:
            return [f"has requested {golf_courses_requested} golf course(s)"]
        return []


async def purga_sus_partidas_rapidas(purge: QuickMatchPurge | None, user_id: UserId) -> None:
    """
    Una partida rapida se borra de verdad cuando la han tirado todos los que siguen
    teniendo cuenta. Con esta ya borrada, puede haber partidas suyas que los demas
    tenian en la papelera y el no: ahora cumplen la regla, y como nadie las ve, nadie
    volveria a pulsar la papelera (26 nov 2026).

    Despues del borrado y con fallo seguro: la cuenta ya no existe, y lo que no se
    pueda limpiar se queda como estaba.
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
