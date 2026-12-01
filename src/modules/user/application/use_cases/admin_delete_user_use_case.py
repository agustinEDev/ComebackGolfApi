"""Caso de Uso: Borrado definitivo de una cuenta de usuario (panel de administración)."""

from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.services.actividad_de_la_cuenta import (
    ActividadDeLaCuenta,
    QuickMatchPurge,
    purga_sus_partidas_rapidas,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.domain.errors.user_errors import (
    UserNotFoundError,
    UserStillReferencedError,
)
from src.modules.user.domain.exceptions import UserHasActivityException
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId

__all__ = ["AdminDeleteUserUseCase", "QuickMatchPurge"]


class AdminDeleteUserUseCase:
    """
    Borra definitivamente la cuenta de un usuario (solo Admin).

    Bloquea el borrado si la cuenta tiene actividad de la que dependen otros
    usuarios o que rompería una restriccion de la base de datos: la regla vive en
    `ActividadDeLaCuenta`, la misma que usa el borrado por el propio usuario.

    En esos casos, el panel de administracion debe ofrecer "Desactivar" en su lugar
    (ver AdminSetUserActiveUseCase).

    Las invitaciones NO bloquean: ambas FKs de `invitations` hacia `users` son
    ON DELETE CASCADE (migracion c7d1e4f8a2b6), asi que las invitaciones enviadas
    y recibidas por la cuenta desaparecen con ella. Bloquear ahi dejaria al admin
    sin salida, porque no existe forma de borrar invitaciones ajenas.

    El borrado queda en el log de seguridad (F-20); uno rechazado, no.
    """

    def __init__(
        self,
        user_uow: UserUnitOfWorkInterface,
        competition_uow: CompetitionUnitOfWorkInterface,
        quick_match_uow: QuickMatchUnitOfWorkInterface,
        golf_course_uow: GolfCourseUnitOfWorkInterface,
        *,
        security_audit: ISecurityAuditLogger,
        quick_match_purge: QuickMatchPurge | None = None,
    ):
        """
        Args:
            user_uow: Unit of Work de usuarios
            competition_uow: Para mirar competiciones, golpes, drafts y partidas
            quick_match_uow: Para mirar partidas rápidas
            golf_course_uow: Para mirar campos solicitados
            security_audit: El log de seguridad, donde queda cada borrado (F-20)
            quick_match_purge: La limpieza de sus partidas rapidas que, al irse el,
                quedan tiradas a la papelera por todos (26 nov 2026)
        """
        self._user_uow = user_uow
        self._competition_uow = competition_uow
        self._quick_match_uow = quick_match_uow
        self._golf_course_uow = golf_course_uow
        self._security_audit = security_audit
        self._quick_match_purge = quick_match_purge

    async def execute(
        self,
        user_id_str: str,
        *,
        actor_user_id: str,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        """Borra la cuenta si no tiene actividad y lo deja en el log de seguridad.

        Raises:
            UserNotFoundError: si no existe
            UserHasActivityException: si tiene actividad de la que dependen otros
        """
        user_id = UserId(user_id_str)

        # Todo con la fila bloqueada y en una transacción (1 dic 2026, como el borrado
        # propio): la actividad que se apunte mientras tanto cuenta, y una clave ajena
        # que la regla no conozca da 409 en vez de un 500.
        # El historial de aceptaciones de los Términos sobrevive al borrado:
        # lo desvincula y lo fecha la propia base de datos (FK SET NULL y
        # trigger BEFORE DELETE ON users), sea cual sea el camino del borrado
        async with self._user_uow:
            user = await self._user_uow.users.find_by_id_for_update(user_id)
            if not user:
                raise UserNotFoundError(f"User not found: {user_id_str}")

            reasons = await self._collect_activity_reasons(user_id)
            if reasons:
                raise UserHasActivityException(reasons)

            try:
                borrada = await self._user_uow.users.delete_by_id_now(user_id)
            except UserStillReferencedError as error:
                raise UserHasActivityException(
                    ["other data still refers to the account"]
                ) from error
        # Otro administrador la borró entre la comprobación y aquí: no se borró nada,
        # así que no se apunta (la ruta lo da como 404)
        if not borrada:
            raise UserNotFoundError(f"User not found: {user_id_str}")

        # Ya borrada: si el log falla, el borrado vale igual
        registra_sin_romper(
            "Account deletion",
            lambda: self._security_audit.log_account_deleted_by_admin(
                user_id=actor_user_id,
                deleted_user_id=str(user_id),  # el canónico, no lo que traía la ruta
                ip_address=ip_address or "unknown",
                user_agent=user_agent or "unknown",
            ),
        )

        await self._purgar_sus_partidas_rapidas(user_id)

    async def _purgar_sus_partidas_rapidas(self, user_id: UserId) -> None:
        """La limpieza de sus partidas rapidas, despues del borrado y sin romper nada."""
        await purga_sus_partidas_rapidas(self._quick_match_purge, user_id)

    async def _collect_activity_reasons(self, user_id: UserId) -> list[str]:
        """
        Los motivos por los que no se puede borrar (vacia si se puede), leidos en la
        transaccion abierta, con la fila del usuario bloqueada.
        """
        return await ActividadDeLaCuenta(
            self._competition_uow, self._quick_match_uow, self._golf_course_uow
        ).motivos_en_la_transaccion_abierta(user_id)
