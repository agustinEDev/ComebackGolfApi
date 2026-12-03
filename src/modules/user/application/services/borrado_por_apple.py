"""
El borrado que pide Apple (ADR-062, decisión de Agustín del 3 dic 2026).

Cuando Apple avisa `account-delete` (su dueño borró el Apple ID) y Apple era la ÚNICA forma
de entrar de la cuenta (sin contraseña ni otro proveedor), la cuenta se borra exactamente
como cuando la borra su dueño desde la app (ADR-059): anonimizada, con su rastro (log,
auditoría, correo, buzón) y las revocaciones. Si algo en juego la retiene, queda pendiente
(`apple_deletion_requested_at`) y se borra sola cuando nada la retenga: lo repasa una vez
al día la tarea de las revocaciones de Apple. Si entretanto vuelve a tener forma de entrar
(se puso contraseña con «¿Olvidaste tu contraseña?», o vinculó otro proveedor), ya no se
borra: su dueño la quiere.
"""

import logging
from collections.abc import Callable
from datetime import datetime

from src.modules.user.application.exceptions import AccountInActiveCompetitionError
from src.modules.user.application.services.anonimiza_la_cuenta import AnonimizaLaCuenta
from src.modules.user.application.services.remata_el_borrado import (
    CuentaBorrada,
    PorQuien,
    RemataElBorrado,
)
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)

# Cuántas pendientes se repasan en una vuelta, como mucho
PENDIENTES_POR_VUELTA = 50


def solo_entra_con_apple(user: User, vinculos: list[UserOAuthAccount]) -> bool:
    """Sin contraseña ni otro proveedor que Apple: si Apple se va, no le queda nada."""
    return not user.has_password and all(v.provider == OAuthProvider.APPLE for v in vinculos)


class BorradoPorApple:
    """Borra (anonimiza) la cuenta que solo entraba con Apple, o la deja pendiente."""

    def __init__(
        self,
        anonimiza: AnonimizaLaCuenta,
        remata: RemataElBorrado,
        *,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        """
        Args:
            anonimiza: La regla común de los borrados (lo que la retiene y el borrado)
            remata: Lo de después del borrado, como el de su dueño
            reloj: La hora de ahora, sin zona (los tests la fijan)
        """
        self._anonimiza = anonimiza
        self._remata = remata
        self._reloj = reloj

    async def en_la_transaccion_abierta(
        self, uow: UserUnitOfWorkInterface, user: User
    ) -> CuentaBorrada | None:
        """
        Con la fila de la cuenta ya bloqueada: la anonimiza, o None si algo en juego la
        retiene (y entonces nada cambia).
        """
        destino, nombre = str(user.email.value), user.first_name
        encoladas: list[RevocacionPendiente] = []
        try:
            borradas = await self._anonimiza.en_la_transaccion_abierta(
                uow, user, self._reloj(), encoladas=encoladas
            )
        except AccountInActiveCompetitionError:
            return None
        return CuentaBorrada(user.id, destino, nombre, borradas, tuple(encoladas))

    async def remata(
        self,
        borrada: CuentaBorrada,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        """Ya confirmada: el mismo rastro que el borrado de su dueño, `deleted_via_apple`."""
        await self._remata.remata(
            borrada, por=PorQuien.APPLE, ip_address=ip_address, user_agent=user_agent
        )

    async def borra_las_pendientes(self, uow: UserUnitOfWorkInterface) -> int:
        """
        Repasa las pendientes: borra las que ya nada retiene y olvida las que volvieron a
        tener forma de entrar. Una que falla no para las demás.

        Casos:

        | Pendiente                               | Resultado                         |
        |-----------------------------------------|-----------------------------------|
        | nada la retiene, sigue sin forma de entrar | borrada (deleted_via_apple)    |
        | algo la retiene todavía                 | sigue pendiente                   |
        | tiene contraseña u otro proveedor       | ya no pendiente; no se borra      |
        | ya anonimizada o sin la marca           | nada                              |

        Returns:
            Cuántas se borraron
        """
        async with uow:
            ids = await uow.users.find_ids_with_apple_deletion_pending(PENDIENTES_POR_VUELTA)
        borradas = 0
        for user_id in ids:
            try:
                borrada = await self._una(uow, user_id)
            except Exception as error:
                logger.warning(
                    "Pending Apple deletion of account %s failed: %s",
                    user_id,
                    type(error).__name__,
                )
                continue
            if borrada is not None:
                await self.remata(borrada)
                borradas += 1
        return borradas

    async def _una(self, uow: UserUnitOfWorkInterface, user_id: UserId) -> CuentaBorrada | None:
        async with uow:
            user = await uow.users.find_by_id_for_update(user_id)
            if user is None or user.is_anonymized or user.apple_deletion_requested_at is None:
                return None
            if user.is_admin or not solo_entra_con_apple(
                user, await uow.oauth_accounts.find_by_user_id(user_id)
            ):
                # Volvió a tener forma de entrar (o es administrador): no se borra
                user.olvida_el_borrado_de_apple()
                await uow.users.save(user)
                logger.info("Pending Apple deletion of account %s dropped", user_id)
                return None
            return await self.en_la_transaccion_abierta(uow, user)
