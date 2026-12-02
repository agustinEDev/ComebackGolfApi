"""
Los datos personales de una cuenta en las tablas del módulo de competición, borrados al
anonimizarla (2 dic 2026, ADR-059). Cumple `IBorradorDeDatosPersonales` del módulo de
usuarios, sin importarlo: la composition root lo inyecta.

Solo las invitaciones que recibió: llevan su correo. Lo demás (inscripciones, partidos,
golpes, grupos de salida, sobres, torneos que creó) es lo jugado con los demás y se queda
a nombre de la cuenta anonimizada. Las invitaciones que mandó llevan el correo de otros,
no el suyo, y son parte de los torneos que organizó: se quedan.

Se busca también por su correo (sin mayúsculas), leído de su fila antes de anonimizarla:
una invitación a su dirección de antes de registrarse no lleva su id.
"""

from collections.abc import Mapping

from sqlalchemy import String, column, delete, func, or_, select, table
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.competition.infrastructure.persistence.sqlalchemy.mappers import (
    invitations_table,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.infrastructure.persistence.filas_afectadas import filas_afectadas

# La fila de `users`, sin importar la infraestructura de usuarios: solo su correo
_users = table("users", column("id", String), column("email", String))


class SQLAlchemyDatosPersonalesDeCompeticion:
    """Borra sus invitaciones recibidas, en la sesión (y la transacción) abierta."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def borra_los_de(self, user_id: UserId) -> Mapping[str, int]:
        """Borra las invitaciones a su id o a su correo; cuántas."""
        su_correo = (
            select(func.lower(_users.c.email))
            .where(_users.c.id == str(user_id.value))
            .scalar_subquery()
        )
        resultado = await self._session.execute(
            delete(invitations_table)
            .where(
                or_(
                    invitations_table.c.invitee_user_id == user_id,
                    func.lower(invitations_table.c.invitee_email) == su_correo,
                )
            )
            .execution_options(synchronize_session=False)
        )
        return {invitations_table.name: filas_afectadas(resultado)}
