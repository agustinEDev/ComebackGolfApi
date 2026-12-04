"""
Un tope a lo que tarda cada consulta de una sesión (`statement_timeout`), para las tareas
que trabajan con un plazo: una consulta lenta no puede comerse el margen del envío de
avisos (ADR-063). Va con `SET LOCAL` en cada transacción de esa sesión (con `set_config`,
parametrizado): al acabar la transacción se va, y la conexión vuelve al pool sin él.
"""

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession

_PON_EL_TOPE = text("SELECT set_config('statement_timeout', :tope, true)")


def con_tope(sesion: AsyncSession, milisegundos: int) -> AsyncSession:
    """La misma sesión, con ese tope en cada transacción que empiece."""

    @event.listens_for(sesion.sync_session, "after_begin")
    def _pon_el_tope(_session, _transaction, conexion) -> None:
        conexion.execute(_PON_EL_TOPE, {"tope": f"{int(milisegundos)}ms"})

    return sesion
