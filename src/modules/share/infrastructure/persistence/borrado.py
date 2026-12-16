"""
Lo compartido de una cuenta que se borra (anonimiza), en la misma transacción del borrado
(ADR-068, ADR-059). Cumple `IBorradorDeDatosPersonales` del módulo de usuarios sin
importarlo: lo inyecta la composition root.

- Sus compartidos se borran: su enlace pasa a la página genérica.
- En los de otros donde sale (por `player_ids`, con su índice GIN), su nombre pasa a
  «Jugador» y su cuenta sale de la lista. Lo ya enviado por WhatsApp no se puede recoger.

La cuenta no se borra (se anonimiza), así que la cascada de `shared_by` no salta: por eso
este borrador. Solo filas de `shares`, que nadie más bloquea en el borrado.
"""

from collections.abc import Mapping

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.share.application.textos_del_compartido import texto
from src.modules.share.domain.entities.share import Share
from src.modules.share.infrastructure.persistence.sqlalchemy.share_mapper import shares_table
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.infrastructure.persistence.filas_afectadas import filas_afectadas


class SQLAlchemyCompartidosDeLaCuenta:
    """Sobre la sesión del borrado."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def borra_los_de(self, user_id: UserId) -> Mapping[str, int]:
        """Cuántos borró y en cuántos de otros cambió su nombre, para el log."""
        c = shares_table.c
        borrados = await self._session.execute(delete(shares_table).where(c.shared_by == user_id))
        resultado = await self._session.execute(
            select(Share)
            .where(c.player_ids.contains((user_id,)))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        donde_sale = list(resultado.scalars())
        for share in donde_sale:
            share.anonimiza(user_id, texto(share.idioma, "jugador_borrado"))
        await self._session.flush()
        return {"shares": filas_afectadas(borrados), "shares_anonymized": len(donde_sale)}
