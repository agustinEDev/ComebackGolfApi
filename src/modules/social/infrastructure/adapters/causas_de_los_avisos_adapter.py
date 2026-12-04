"""
Las causas de los avisos al móvil vistas desde el módulo social (ADR-063): los bloqueos
entre cuentas y si un evento de Actividad o una solicitud de amistad siguen ahí. Cumple
`ICausasDeLosAvisos` del módulo de usuarios sin que este lea las tablas sociales.

Cada consulta lleva sus ids en un solo parámetro (un array, `= ANY`): con miles de
destinatarios, una lista `IN` pasaría del tope de parámetros de asyncpg y desharía la
causa del aviso.
"""

from collections.abc import Collection
from uuid import UUID

from sqlalchemy import String, any_, bindparam, cast, select
from sqlalchemy.dialects.postgresql import (
    ARRAY,
    UUID as UUID_DE_POSTGRES,
)
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.social.domain.value_objects.friendship_status import FriendshipStatus
from src.modules.social.infrastructure.persistence.mappers.activity_event_mapper import (
    activity_events_table,
)
from src.modules.social.infrastructure.persistence.mappers.friendship_mapper import (
    friendships_table,
)
from src.modules.user.application.ports.causas_de_los_avisos_port import Origen, Pareja
from src.modules.user.domain.value_objects.aviso_push import PushSource


def _textos(nombre: str, valores: Collection[str]):
    return bindparam(nombre, value=sorted(set(valores)), type_=ARRAY(String(36)))


class SQLAlchemyCausasDeLosAvisos:
    """Sobre la sesión (y la transacción) abierta."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def bloqueadas(self, parejas: Collection[Pareja]) -> set[Pareja]:
        if not parejas:
            return set()
        ids = {str(u.value) for pareja in parejas for u in pareja}
        c = friendships_table.c
        filas = await self._session.execute(
            select(c.requester_id, c.addressee_id).where(
                c.status == FriendshipStatus.BLOCKED,
                cast(c.requester_id, String) == any_(_textos("pide", ids)),
                cast(c.addressee_id, String) == any_(_textos("recibe", ids)),
            )
        )
        bloqueadas = {frozenset((str(_valor(a)), str(_valor(b)))) for a, b in filas.all()}
        return {(u, a) for u, a in parejas if frozenset((str(u.value), str(a.value))) in bloqueadas}

    async def siguen(self, origenes: Collection[Origen]) -> set[Origen]:
        eventos = [i for k, i in origenes if k is PushSource.ACTIVITY_EVENT]
        solicitudes = [i for k, i in origenes if k is PushSource.FRIEND_REQUEST]
        vivos: set[Origen] = set()
        uuids = [u for u in (_uuid_o_none(i) for i in eventos) if u is not None]
        if uuids:
            filas = await self._session.execute(
                select(activity_events_table.c.id).where(
                    activity_events_table.c.id
                    == any_(bindparam("eventos", value=uuids, type_=ARRAY(UUID_DE_POSTGRES)))
                )
            )
            vivos |= {(PushSource.ACTIVITY_EVENT, str(i)) for i in filas.scalars().all()}
        if solicitudes:
            c = friendships_table.c
            filas = await self._session.execute(
                select(c.id).where(
                    cast(c.id, String) == any_(_textos("solicitudes", solicitudes)),
                    c.status == FriendshipStatus.PENDING,
                )
            )
            vivos |= {
                (PushSource.FRIEND_REQUEST, str(_valor(i)).strip()) for i in filas.scalars().all()
            }
        return vivos


def _valor(id_: object) -> object:
    """El valor de un id del dominio (o el id tal cual)."""
    return getattr(id_, "value", id_)


def _uuid_o_none(valor: str) -> UUID | None:
    try:
        return UUID(str(valor))
    except ValueError:
        return None
