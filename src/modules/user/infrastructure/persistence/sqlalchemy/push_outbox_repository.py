"""
La cola de avisos al móvil en Postgres (ADR-063).

Es también el buzón (`IBuzonDeAvisos`) que usan los casos de uso que causan avisos: se
crea sobre la sesión de su unidad de trabajo y escribe sin confirmar, así que el aviso
entra o no con lo que lo causa.
"""

from collections.abc import Collection, Sequence
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    UUID as UUID_DE_LA_TABLA,
    and_,
    column,
    delete,
    func,
    or_,
    select,
    table,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.user.domain.entities.aviso_en_cola import AvisoEnCola, OutboxStatus
from src.modules.user.domain.repositories.push_outbox_repository_interface import (
    PushOutboxRepositoryInterface,
)
from src.modules.user.domain.value_objects.aviso_push import (
    AvisoPush,
    PushKind,
    PushReason,
    PushSource,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.sqlalchemy.push_outbox_mapper import (
    push_outbox_table,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.push_token_mapper import (
    push_tokens_table,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.user_device_mapper import (
    user_devices_table,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.infrastructure.persistence.filas_afectadas import filas_afectadas

# Las amistades son del módulo social: aquí solo se lee si hay un bloqueo entre dos
# cuentas, con una referencia ligera a la tabla y sin importar su infraestructura
_amistades = table(
    "friendships",
    column("id"),
    column("requester_id"),
    column("addressee_id"),
    column("status"),
)
_BLOQUEADA = "BLOCKED"
_PENDIENTE = "PENDING"
# Los eventos de Actividad, igual: solo si siguen ahí
_eventos = table("activity_events", column("id", UUID_DE_LA_TABLA(as_uuid=True)))


class SQLAlchemyPushOutboxRepository(PushOutboxRepositoryInterface):
    """Sobre la tabla, en la sesión (y la transacción) abierta, sin confirmar nunca."""

    def __init__(self, session: AsyncSession):
        self._session = session

    # === El buzón: encolar desde lo que causa el aviso ===

    async def encola(self, avisos: Sequence[AvisoPush], ahora: datetime | None = None) -> int:
        """
        Encola en la transacción abierta. Fuera: quien no tiene tokens en un dispositivo
        activo y la alerta causada por alguien con quien hay un bloqueo (en cualquier
        sentido: el que bloqueó a quien lo recibe tampoco existe para él).

        El número se encola siempre, aunque ya espere otro sin reclamar: si se saltara, el
        envío podría reclamar ese y calcular el número antes de que esto se confirme, y el
        icono se quedaría atrasado. Los de un usuario se juntan al enviar.
        """
        if not avisos:
            return 0
        ahora = ahora or ahora_utc_sin_zona()
        destinatarios = {a.user_id for a in avisos}
        con_tokens = await self._con_tokens(destinatarios)
        bloqueos = await self._bloqueos(
            {(a.user_id, a.actor_id) for a in avisos if a.actor_id is not None}
        )

        filas = []
        for aviso in avisos:
            if aviso.user_id not in con_tokens:
                continue
            if aviso.actor_id is not None and (aviso.user_id, aviso.actor_id) in bloqueos:
                continue
            filas.append(
                {
                    "id": uuid4(),
                    "user_id": aviso.user_id,
                    "kind": aviso.kind.value,
                    "reason": aviso.reason.value if aviso.reason else None,
                    "params": dict(aviso.params),
                    "actor_id": str(aviso.actor_id.value) if aviso.actor_id else None,
                    "group_key": aviso.group_key,
                    "source_kind": aviso.source_kind.value if aviso.source_kind else None,
                    "source_id": aviso.source_id,
                    "status": OutboxStatus.PENDING.value,
                    "attempts": 0,
                    "due_at": ahora,
                    "created_at": ahora,
                }
            )
        if filas:
            await self._session.execute(insert(push_outbox_table).values(filas))
        return len(filas)

    async def _con_tokens(self, usuarios: set[UserId]) -> set[UserId]:
        dispositivos = user_devices_table.c
        filas = await self._session.execute(
            select(dispositivos.user_id)
            .distinct()
            .join(push_tokens_table, push_tokens_table.c.device_id == dispositivos.id)
            .where(dispositivos.user_id.in_(list(usuarios)), dispositivos.is_active.is_(True))
        )
        return {UserId(str(u)) for u in filas.scalars().all()}

    async def _bloqueos(self, parejas: set[tuple[UserId, UserId]]) -> set[tuple[UserId, UserId]]:
        """De las parejas (destinatario, actor), las que tienen un bloqueo entre ellas."""
        if not parejas:
            return set()
        ids = sorted({str(u.value) for pareja in parejas for u in pareja})
        filas = await self._session.execute(
            select(_amistades.c.requester_id, _amistades.c.addressee_id).where(
                _amistades.c.status == _BLOQUEADA,
                _amistades.c.requester_id.in_(ids),
                _amistades.c.addressee_id.in_(ids),
            )
        )
        bloqueadas = {frozenset((str(a).strip(), str(b).strip())) for a, b in filas.all()}
        return {(u, a) for u, a in parejas if frozenset((str(u.value), str(a.value))) in bloqueadas}

    async def sin_causa(self, avisos: Sequence[AvisoEnCola]) -> set[UUID]:
        """
        De esas alertas, las que ya no deben sonar: hay un bloqueo entre su destinatario y
        quien la causó, o su origen ya no está (el evento de Actividad se retiró; la
        solicitud de amistad se aceptó, se rechazó, se canceló o acabó en bloqueo).
        """
        alertas = [a for a in avisos if a.es_alerta]
        if not alertas:
            return set()
        bloqueos = await self._bloqueos(
            {(a.user_id, a.actor_id) for a in alertas if a.actor_id is not None}
        )
        eventos = await self._existen(
            _eventos.c.id,
            [a.source_id for a in alertas if a.source_kind is PushSource.ACTIVITY_EVENT],
            como_uuid=True,
        )
        solicitudes = await self._existen(
            _amistades.c.id,
            [a.source_id for a in alertas if a.source_kind is PushSource.FRIEND_REQUEST],
            _amistades.c.status == _PENDIENTE,
        )
        vivos = {PushSource.ACTIVITY_EVENT: eventos, PushSource.FRIEND_REQUEST: solicitudes}
        return {
            a.id
            for a in alertas
            if (a.actor_id is not None and (a.user_id, a.actor_id) in bloqueos)
            or (a.source_kind is not None and a.source_id not in vivos[a.source_kind])
        }

    async def _existen(
        self, columna, ids: list[str | None], *condiciones, como_uuid: bool = False
    ) -> set[str]:
        """Cuáles de esos ids están (con las condiciones). Un id mal formado no está."""
        textos = sorted({i for i in ids if i})
        validos: list[object] = (
            [u for u in (_uuid_o_none(i) for i in textos) if u is not None]
            if como_uuid
            else list(textos)
        )
        if not validos:
            return set()
        filas = await self._session.execute(
            select(columna).where(columna.in_(validos), *condiciones)
        )
        return {str(f).strip() for f in filas.scalars().all()}

    # === El envío ===

    async def reclama(
        self, ahora: datetime, hasta: datetime, limite: int
    ) -> tuple[UUID, list[AvisoEnCola]]:
        """
        Reclama usuarios enteros: todos los avisos que les tocan de los `limite` usuarios
        con el aviso más antiguo. Así los de un usuario salen juntos (un resumen, un grupo)
        y no repartidos entre dos vueltas.
        """
        c = push_outbox_table.c
        lease_id = uuid4()
        toca = (
            c.status == OutboxStatus.PENDING.value,
            c.due_at <= ahora,
            or_(c.leased_until.is_(None), c.leased_until < ahora),
        )
        usuarios = (
            select(c.user_id)
            .where(*toca)
            .group_by(c.user_id)
            .order_by(func.min(c.due_at), c.user_id)
            .limit(limite)
        )
        libres = (
            select(c.id)
            .where(*toca, c.user_id.in_(usuarios.scalar_subquery()))
            .with_for_update(skip_locked=True)
        )
        filas = await self._session.execute(
            update(push_outbox_table)
            .where(c.id.in_(libres.scalar_subquery()))
            .values(lease_id=lease_id, leased_until=hasta)
            .returning(*push_outbox_table.c)
            .execution_options(synchronize_session=False)
        )
        avisos = [_aviso_de_la_fila(f) for f in filas.all()]
        avisos.sort(key=lambda a: (a.due_at, str(a.id)))
        return lease_id, avisos

    async def enviados_desde(
        self, grupos: Collection[tuple[UserId, str]], desde: datetime
    ) -> dict[tuple[UserId, str], datetime]:
        if not grupos:
            return {}
        c = push_outbox_table.c
        filas = await self._session.execute(
            select(c.user_id, c.group_key, func.max(c.finished_at))
            .where(
                c.status == OutboxStatus.SENT.value,
                c.finished_at >= desde,
                tuple_(c.user_id, c.group_key).in_([(u.value, g) for u, g in grupos]),
            )
            .group_by(c.user_id, c.group_key)
        )
        return {(UserId(str(u)), g): cuando for u, g, cuando in filas.all()}

    async def devuelve(self, avisos: Sequence[AvisoEnCola], lease_id: UUID) -> int:
        c = push_outbox_table.c
        guardados = 0
        for aviso in avisos:
            resultado = await self._session.execute(
                update(push_outbox_table)
                .where(and_(c.id == aviso.id, c.lease_id == lease_id))
                .values(
                    status=aviso.status.value,
                    attempts=aviso.attempts,
                    due_at=aviso.due_at,
                    finished_at=aviso.finished_at,
                    quiet_held=aviso.quiet_held,
                    lease_id=None,
                    leased_until=None,
                )
                .execution_options(synchronize_session=False)
            )
            guardados += filas_afectadas(resultado) or 0
        return guardados

    async def purga(self, antes: datetime) -> int:
        c = push_outbox_table.c
        resultado = await self._session.execute(
            delete(push_outbox_table)
            .where(c.status != OutboxStatus.PENDING.value, c.finished_at < antes)
            .execution_options(synchronize_session=False)
        )
        return filas_afectadas(resultado) or 0


def _aviso_de_la_fila(fila) -> AvisoEnCola:
    return AvisoEnCola(
        id=fila.id,
        user_id=fila.user_id if isinstance(fila.user_id, UserId) else UserId(str(fila.user_id)),
        kind=PushKind(fila.kind),
        reason=PushReason(fila.reason) if fila.reason else None,
        params=dict(fila.params or {}),
        actor_id=UserId(fila.actor_id) if fila.actor_id else None,
        group_key=fila.group_key,
        created_at=fila.created_at,
        due_at=fila.due_at,
        attempts=fila.attempts,
        status=OutboxStatus(fila.status),
        finished_at=fila.finished_at,
        lease_id=fila.lease_id,
        quiet_held=fila.quiet_held,
        source_kind=PushSource(fila.source_kind) if fila.source_kind else None,
        source_id=fila.source_id,
        leased_until=fila.leased_until,
    )


def _uuid_o_none(valor: object) -> UUID | None:
    try:
        return UUID(str(valor))
    except ValueError:
        return None
