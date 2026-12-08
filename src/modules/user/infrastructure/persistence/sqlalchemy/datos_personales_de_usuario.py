"""
Los datos personales de una cuenta en las tablas del módulo de usuarios, borrados al
anonimizarla (2 dic 2026, ADR-059). Cumple `IBorradorDeDatosPersonales`.

- Fuera: sus cuentas de Google, sus dispositivos y sesiones, su historial de contraseñas
  y sus fotos de avatar subidas.
- Su cola de avisos al móvil la borra otro borrador, el último (ADR-063): la cola no
  tiene clave ajena a `users` y una causa que ya bloqueó lo suyo (una invitación) encola
  juntando su BADGE con el que espera. Si el borrado bloqueara esa fila antes de borrar
  las invitaciones, se esperarían en cruz.
- Se quedan: sus aceptaciones de los Términos, la prueba que la política de privacidad
  guarda 3 años. Se fechan ahora (`user_deleted_at`, como el disparador al borrar una
  fila de `users`): sin esa fecha, la purga de los 3 años no las encontraría nunca.
"""

from collections.abc import Mapping

from sqlalchemy import delete, func, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.sqlalchemy.password_history_mapper import (
    password_history_table,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.push_outbox_mapper import (
    push_outbox_table,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.refresh_token_mapper import (
    refresh_tokens_table,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.terms_acceptance_mapper import (
    terms_acceptances_table,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.user_avatar_upload_mapper import (
    user_avatar_uploads_table,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.user_device_mapper import (
    user_devices_table,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.user_oauth_account_mapper import (
    user_oauth_accounts_table,
)
from src.shared.infrastructure.persistence.filas_afectadas import filas_afectadas

# En este orden: los tokens antes que los dispositivos de los que cuelgan
_TABLAS_QUE_SE_BORRAN = (
    refresh_tokens_table,
    user_devices_table,
    user_oauth_accounts_table,
    password_history_table,
    user_avatar_uploads_table,
)


class SQLAlchemyDatosPersonalesDeUsuario:
    """Borra lo suyo de las tablas de usuarios, en la sesión (y la transacción) abierta."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def borra_los_de(self, user_id: UserId) -> Mapping[str, int]:
        """Borra sus filas y fecha sus aceptaciones de los Términos; cuántas de cada."""
        borradas: dict[str, int] = {}
        for tabla in _TABLAS_QUE_SE_BORRAN:
            resultado = await self._session.execute(
                delete(tabla)
                .where(tabla.c.user_id == user_id)
                .execution_options(synchronize_session=False)
            )
            borradas[tabla.name] = filas_afectadas(resultado)
        fechadas = await self._session.execute(
            update(terms_acceptances_table)
            .where(
                terms_acceptances_table.c.user_id == user_id,
                terms_acceptances_table.c.user_deleted_at.is_(None),
            )
            .values(user_deleted_at=func.now())
            .execution_options(synchronize_session=False)
        )
        borradas["terms_acceptances_dated"] = filas_afectadas(fechadas)
        return borradas


class SQLAlchemyColaDeAvisosDeLaCuenta:
    """
    Borra la cola de avisos al móvil de la cuenta (ADR-063). El último borrador: después de
    las invitaciones, para no tomar la fila de su BADGE antes que una causa que ya bloqueó
    la suya y encola.
    """

    def __init__(self, session: AsyncSession):
        self._session = session

    async def borra_los_de(self, user_id: UserId) -> Mapping[str, int]:
        """Sus filas de `push_outbox`, todas; cuántas."""
        resultado = await self._session.execute(
            delete(push_outbox_table)
            .where(push_outbox_table.c.user_id == user_id)
            .execution_options(synchronize_session=False)
        )
        return {push_outbox_table.name: filas_afectadas(resultado)}
