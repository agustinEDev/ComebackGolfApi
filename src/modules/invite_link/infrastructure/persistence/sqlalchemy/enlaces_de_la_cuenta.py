"""
Los enlaces de invitación de una cuenta que se borra (anonimiza): se ANULAN todos, en la
misma transacción del borrado (ADR-066, Agustín 10 dic 2026). Cumple
`IBorradorDeDatosPersonales` del módulo de usuarios sin importarlo: lo inyecta la
composition root.

No se borran: quien pulse uno ve que está anulado (REVOKED), y la vista previa ya no da
el nombre de una cuenta anonimizada. Solo filas de `invite_links`, que nadie más bloquea
en el borrado: el orden de ADR-059 (la cuenta primero) se mantiene.
"""

from collections.abc import Mapping

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.invite_link.infrastructure.persistence.mappers.invite_link_mapper import (
    invite_links_table,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.infrastructure.persistence.filas_afectadas import filas_afectadas


class SQLAlchemyEnlacesDeLaCuenta:
    """Anula los enlaces vivos de la cuenta, sobre la sesión del borrado."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def borra_los_de(self, user_id: UserId) -> Mapping[str, int]:
        """Cuántos enlaces vivos anuló, para el log."""
        c = invite_links_table.c
        resultado = await self._session.execute(
            update(invite_links_table)
            .where(c.created_by == user_id, c.revoked_at.is_(None))
            .values(revoked_at=ahora_utc_sin_zona())
        )
        return {"invite_links": filas_afectadas(resultado)}
