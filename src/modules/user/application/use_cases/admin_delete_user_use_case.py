"""Caso de Uso: borrar una cuenta de usuario desde el panel de administración."""

import logging
from collections.abc import Callable
from datetime import datetime

from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.services.actividad_de_la_cuenta import (
    QuickMatchPurge,
    purga_sus_partidas_rapidas,
)
from src.modules.user.application.services.anonimiza_la_cuenta import AnonimizaLaCuenta
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.errors.user_errors import UserNotFoundError
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

__all__ = ["AdminDeleteUserUseCase", "QuickMatchPurge"]

logger = logging.getLogger(__name__)


class AdminDeleteUserUseCase:
    """
    Borra la cuenta de un usuario (solo Admin): la anonimiza, con la misma regla que el
    borrado por el propio usuario (`AnonimizaLaCuenta`, 2 dic 2026, ADR-059).

    Si está en algo que sigue en juego, AccountInActiveCompetitionError con la lista de
    qué (la ruta da 409 con ella). Una cuenta ya anonimizada no existe para esto (404).

    El borrado queda en el log de seguridad (F-20); uno rechazado, no.
    """

    def __init__(
        self,
        user_uow: UserUnitOfWorkInterface,
        anonimiza: AnonimizaLaCuenta,
        *,
        security_audit: ISecurityAuditLogger,
        quick_match_purge: QuickMatchPurge | None = None,
        revocaciones: IntentaLasRevocaciones | None = None,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        """
        Args:
            user_uow: Unit of Work de usuarios
            anonimiza: La regla común de los dos borrados (lo que la retiene y el borrado)
            security_audit: El log de seguridad, donde queda cada borrado (F-20)
            quick_match_purge: La limpieza de sus partidas rapidas que, al irse el,
                quedan tiradas a la papelera por todos (26 nov 2026)
            revocaciones: Revoca ya, tras el borrado, los tokens de Apple encolados
            reloj: La hora de ahora, sin zona (los tests la fijan)
        """
        self._user_uow = user_uow
        self._anonimiza = anonimiza
        self._security_audit = security_audit
        self._quick_match_purge = quick_match_purge
        self._revocaciones = revocaciones
        self._reloj = reloj

    async def execute(
        self,
        user_id_str: str,
        *,
        actor_user_id: str,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        """Anonimiza la cuenta si nada la retiene y lo deja en el log de seguridad.

        Raises:
            UserNotFoundError: si no existe o ya está anonimizada
            AccountInActiveCompetitionError: si está en algo que sigue en juego
        """
        user_id = UserId(user_id_str)

        # Todo con la fila bloqueada y en una transacción: lo que se apunte mientras
        # tanto cuenta. Las aceptaciones de los Términos se quedan, fechadas para su
        # purga a los 3 años (lo hace el borrador de usuarios)
        encoladas: list[RevocacionPendiente] = []
        async with self._user_uow:
            user = await self._user_uow.users.find_by_id_for_update(user_id)
            if user is None or user.is_anonymized:
                raise UserNotFoundError(f"User not found: {user_id_str}")
            borradas = await self._anonimiza.en_la_transaccion_abierta(
                self._user_uow, user, self._reloj(), encoladas=encoladas
            )

        logger.info("Account %s anonymized by an admin; rows removed: %s", user_id, borradas)
        # Ya hecho: si el log falla, el borrado vale igual
        registra_sin_romper(
            "Account deletion",
            lambda: self._security_audit.log_account_deleted_by_admin(
                user_id=actor_user_id,
                deleted_user_id=str(user_id),  # el canónico, no lo que traía la ruta
                ip_address=ip_address or "unknown",
                user_agent=user_agent or "unknown",
            ),
        )

        await purga_sus_partidas_rapidas(self._quick_match_purge, user_id)

        # Lo último: Apple, en su propia sesión y lo mejor posible (lo que falle, a la cola)
        if self._revocaciones is not None:
            await self._revocaciones.intenta(encoladas)
