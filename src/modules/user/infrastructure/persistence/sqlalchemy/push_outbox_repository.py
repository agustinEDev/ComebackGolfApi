"""
La cola de avisos al móvil en Postgres (ADR-063).

Es también el buzón (`IBuzonDeAvisos`) que usan los casos de uso que causan avisos: se
crea sobre la sesión de su unidad de trabajo y escribe sin confirmar, así que el aviso
entra o no con lo que lo causa. Los bloqueos y los orígenes los dice el módulo social
(`ICausasDeLosAvisos`): aquí no se leen sus tablas.

Nada de listas `IN` largas ni de un INSERT con todas las filas en una sentencia: con miles
de destinatarios pasarían del tope de parámetros de asyncpg y desharían la causa. Los ids
van en un array (`= ANY`) y las filas, en lotes.
"""

from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    UUID as UUID_DE_LA_TABLA,
    String,
    and_,
    any_,
    bindparam,
    case,
    cast,
    delete,
    func,
    or_,
    select,
    text,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.user.application.ports.causas_de_los_avisos_port import (
    SIN_CAUSAS_RETIRADAS,
    ICausasDeLosAvisos,
)
from src.modules.user.domain.entities.aviso_en_cola import (
    AvisoEnCola,
    OutboxStatus,
    un_numero_esperando,
)
from src.modules.user.domain.repositories.push_outbox_repository_interface import (
    PushOutboxRepositoryInterface,
)
from src.modules.user.domain.value_objects.aviso_push import (
    UNA_AL_DIA_POR_PARTIDA,
    VENTANA_DE_LAS_PARTIDAS,
    VENTANA_DE_LAS_SOLICITUDES,
    AvisoPush,
    PushKind,
    PushReason,
    PushSource,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.sqlalchemy.push_outbox_mapper import (
    NUMERO_QUE_ESPERA,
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

LOTE_DE_LA_PURGA = 5000

# Devolver la tanda entera en una sentencia, con sus valores en arrays (unnest), y solo
# las filas que siguen siendo de esa vuelta
_DEVUELVE = text(
    """
    UPDATE push_outbox AS t
       SET status = v.status, attempts = v.attempts, due_at = v.due_at,
           finished_at = v.finished_at, quiet_held = v.quiet_held,
           lease_id = NULL, leased_until = NULL
      FROM unnest(CAST(:ids AS uuid[]), CAST(:estados AS varchar[]),
                  CAST(:intentos AS integer[]), CAST(:tocan AS timestamp[]),
                  CAST(:terminan AS timestamp[]), CAST(:silencio AS boolean[]))
           AS v(id, status, attempts, due_at, finished_at, quiet_held)
     WHERE t.id = v.id AND t.lease_id = :lease_id
    RETURNING t.id
    """
)


def _textos(nombre: str, valores: Collection[str]):
    """Unos ids como un solo parámetro (un array), para `= ANY`."""
    return bindparam(nombre, value=sorted(set(valores)), type_=ARRAY(String(36)))


def _ahora_en_la_base():
    """La hora de la base de datos, en UTC y sin zona, como las columnas."""
    return func.timezone("UTC", func.now())


# En `session.info`: la transacción y los usuarios cuyo número ya entró en ella
_NUMEROS_DE_LA_TRANSACCION = "push_outbox_numeros_de_la_transaccion"


class SQLAlchemyPushOutboxRepository(PushOutboxRepositoryInterface):
    """Sobre la tabla, en la sesión (y la transacción) abierta, sin confirmar nunca."""

    def __init__(
        self,
        session: AsyncSession,
        causas: ICausasDeLosAvisos = SIN_CAUSAS_RETIRADAS,
        reloj=ahora_utc_sin_zona,
    ):
        """
        Args:
            session: La de la unidad de trabajo de lo que causa el aviso
            causas: Los bloqueos, del módulo social (la composition root lo cablea)
            reloj: La hora de ahora, en UTC y sin zona
        """
        self._session = session
        self._causas = causas
        self.reloj = reloj

    # === El buzón: encolar desde lo que causa el aviso ===

    async def encola(self, avisos: Sequence[AvisoPush]) -> int:
        """
        Encola en la transacción abierta. Fuera: quien no tiene tokens en un dispositivo
        activo y la alerta causada por alguien con quien hay un bloqueo (en cualquier
        sentido). Una solicitud de amistad de la misma persona en las últimas 24 h solo
        cambia el número (anti acoso); igual una partida rápida reabierta o terminada que
        ya sonó en las últimas 24 h para ese destinatario, esa partida y ese motivo.

        El número del icono, uno por usuario: si ya espera uno sin reclamar, se toca (y
        queda bloqueado hasta que esto se confirme: el envío no lo reclama antes, así que
        nunca calcula el número sin la causa). Si ya se reclamó, entra otro.
        """
        if not avisos:
            return 0
        ahora = self.reloj()
        destinatarios = {a.user_id for a in avisos}
        con_tokens = await self._con_tokens(destinatarios)
        parejas = {(a.user_id, a.actor_id) for a in avisos if a.actor_id is not None}
        bloqueos = await self._causas.bloqueadas(parejas)
        ya_pedidas = await self._solicitudes_recientes(
            {(a.user_id, a.actor_id) for a in avisos if _es_solicitud(a) and a.actor_id},
            ahora - VENTANA_DE_LAS_SOLICITUDES,
        )
        ya_avisadas = await self._partidas_recientes(
            {c for a in avisos if (c := a.clave_por_partida) is not None},
            ahora - VENTANA_DE_LAS_PARTIDAS,
        )

        alertas: list[dict] = []
        numeros: dict[UserId, dict] = {}
        for original in avisos:
            aviso = original
            if aviso.user_id not in con_tokens:
                continue
            if aviso.actor_id is not None and (aviso.user_id, aviso.actor_id) in bloqueos:
                continue
            aviso = _sin_acoso(aviso, ya_pedidas, ya_avisadas)
            if aviso.kind is PushKind.BADGE:
                numeros.setdefault(aviso.user_id, _fila(aviso, ahora))
            else:
                alertas.append(_fila(aviso, ahora))
        if alertas:
            # Varias filas: executemany, en lotes (nunca un VALUES con todas)
            await self._session.execute(insert(push_outbox_table), alertas)
        # Los números ya tocados en esta transacción no se vuelven a tocar: su fila ya
        # está bloqueada, y volver a por ella tras bloquear otras podría cruzarse con otra
        # transacción que las bloquea en el orden contrario (lo normal es encolar una vez)
        ya_en_cola = self._numeros_de_la_transaccion()
        numeros = {u: f for u, f in numeros.items() if u not in ya_en_cola}
        ya_en_cola.update(numeros)
        if numeros:
            alta = insert(push_outbox_table)
            # En el orden de los usuarios: dos causas a la vez bloquean en el mismo orden
            await self._session.execute(
                alta.on_conflict_do_update(
                    index_elements=["user_id"],
                    index_where=NUMERO_QUE_ESPERA,
                    set_={"due_at": alta.excluded.due_at},
                ),
                [numeros[u] for u in sorted(numeros, key=lambda u: str(u.value))],
            )
        return len(alertas) + len(numeros)

    def _numeros_de_la_transaccion(self) -> set[UserId]:
        """Los usuarios a los que ya se encoló el número en la transacción abierta."""
        sesion = self._session.sync_session
        transaccion = sesion.get_transaction()
        guardado = sesion.info.get(_NUMEROS_DE_LA_TRANSACCION)
        if transaccion is None:
            return set()
        if guardado is None or guardado[0] is not transaccion:
            guardado = (transaccion, set())
            sesion.info[_NUMEROS_DE_LA_TRANSACCION] = guardado
        return guardado[1]

    async def traslada_origenes(self, de_a: Mapping[str, str]) -> None:
        """Las alertas pendientes de cada evento viejo pasan a su sustituto."""
        c = push_outbox_table.c
        for viejo, nuevo in de_a.items():
            await self._session.execute(
                update(push_outbox_table)
                .where(
                    c.source_kind == PushSource.ACTIVITY_EVENT.value,
                    c.source_id == viejo,
                    c.status == OutboxStatus.PENDING.value,
                )
                .values(source_id=nuevo)
                .execution_options(synchronize_session=False)
            )

    async def sustituye_alertas(self, de_a: Mapping[str, AvisoPush]) -> None:
        """Las alertas pendientes de cada evento viejo pasan a ser la de su sustituto."""
        c = push_outbox_table.c
        for viejo, nueva in de_a.items():
            await self._session.execute(
                update(push_outbox_table)
                .where(
                    c.source_kind == PushSource.ACTIVITY_EVENT.value,
                    c.source_id == viejo,
                    c.status == OutboxStatus.PENDING.value,
                )
                .values(
                    reason=nueva.reason.value if nueva.reason else None,
                    params=dict(nueva.params),
                    actor_id=str(nueva.actor_id.value) if nueva.actor_id else None,
                    group_key=nueva.group_key,
                    source_id=nueva.source_id,
                )
                .execution_options(synchronize_session=False)
            )

    async def _con_tokens(self, usuarios: set[UserId]) -> set[UserId]:
        dispositivos = user_devices_table.c
        filas = await self._session.execute(
            select(dispositivos.user_id)
            .distinct()
            .join(push_tokens_table, push_tokens_table.c.device_id == dispositivos.id)
            .where(
                cast(dispositivos.user_id, String)
                == any_(_textos("usuarios", {str(u.value) for u in usuarios})),
                dispositivos.is_active.is_(True),
            )
        )
        return {UserId(str(u)) for u in filas.scalars().all()}

    async def _solicitudes_recientes(
        self, parejas: set[tuple[UserId, UserId]], desde: datetime
    ) -> set[tuple[UserId, UserId]]:
        """De esas parejas (destinatario, actor), las que ya tienen una solicitud que sonó."""
        if not parejas:
            return set()
        c = push_outbox_table.c
        filas = await self._session.execute(
            select(c.user_id, c.actor_id).where(
                c.reason == PushReason.FRIEND_REQUEST.value,
                c.created_at >= desde,
                cast(c.user_id, String)
                == any_(_textos("destinos", {str(u.value) for u, _ in parejas})),
                c.actor_id == any_(_textos("actores", {str(a.value) for _, a in parejas})),
            )
        )
        hechas = {(str(u).strip(), str(a).strip()) for u, a in filas.all()}
        return {(u, a) for u, a in parejas if (str(u.value), str(a.value)) in hechas}

    async def _partidas_recientes(
        self, claves: set[tuple[UserId, str, PushReason]], desde: datetime
    ) -> set[tuple[UserId, str, PushReason]]:
        """
        De esas (destinatario, partida, motivo), las que ya tienen una alerta encolada desde
        `desde`, o ENVIADA desde entonces: una que esperó a las 08:00 (horas de silencio)
        cuenta sus 24 h también desde que sonó (CodeRabbit).
        """
        if not claves:
            return set()
        c = push_outbox_table.c
        partida = c.params["quick_match_id"].astext
        filas = await self._session.execute(
            select(c.user_id, partida, c.reason).where(
                c.reason.in_(sorted(r.value for r in UNA_AL_DIA_POR_PARTIDA)),
                or_(
                    c.created_at >= desde,
                    and_(c.status == OutboxStatus.SENT.value, c.finished_at >= desde),
                ),
                cast(c.user_id, String)
                == any_(_textos("destinos_p", {str(u.value) for u, _, _ in claves})),
                partida == any_(_textos("partidas", {p for _, p, _ in claves})),
            )
        )
        hechas = {(str(u).strip(), p, r) for u, p, r in filas.all()}
        return {(u, p, r) for u, p, r in claves if (str(u.value), p, r.value) in hechas}

    # === El envío ===

    async def reclama(
        self, ahora: datetime, hasta: datetime, limite: int
    ) -> tuple[UUID, list[AvisoEnCola]]:
        """
        Reclama usuarios enteros: todos los avisos que les tocan de los `limite` usuarios
        que más esperan, primero los que tienen alguna alerta. El plazo se mide con el
        reloj de la base de datos (el mismo para todos los procesos); a quien llama se le
        devuelve en el suyo (`ahora` más lo mismo).
        """
        # Lo que se reclame deja de esperar: el número que llegue después en esta misma
        # transacción tiene que entrar como uno nuevo
        self._numeros_de_la_transaccion().clear()
        c = push_outbox_table.c
        lease_id = uuid4()
        plazo = hasta - ahora
        en_la_base: datetime = await self._session.scalar(select(_ahora_en_la_base())) or ahora
        toca = (
            c.status == OutboxStatus.PENDING.value,
            c.due_at <= ahora,
            or_(c.leased_until.is_(None), c.leased_until < en_la_base),
        )
        con_alerta = func.bool_or(c.kind == PushKind.ALERT.value)
        usuarios = (
            select(c.user_id)
            .where(*toca)
            .group_by(c.user_id)
            .order_by(case((con_alerta, 0), else_=1), func.min(c.due_at), c.user_id)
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
            .values(lease_id=lease_id, leased_until=en_la_base + plazo)
            .returning(*push_outbox_table.c)
            .execution_options(synchronize_session=False)
        )
        avisos = [_aviso_de_la_fila(f) for f in filas.all()]
        for aviso in avisos:
            aviso.leased_until = hasta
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
        """
        En una sentencia: cada aviso con su estado, solo si sigue siendo de esa vuelta.
        Un número que vuelve a esperar (un fallo) ocupa el sitio del que haya llegado
        mientras tanto (el único por usuario): ese se borra, y este lo cubre.
        """
        if not avisos:
            return 0
        c = push_outbox_table.c
        # Primero, bloquear las que siguen siendo de esta vuelta: quien perdió el plazo no
        # cambia nada (ni el número que espera de nadie)
        nuestras = set(
            (
                await self._session.execute(
                    select(c.id)
                    .where(
                        c.id
                        == any_(
                            bindparam(
                                "mias", value=[a.id for a in avisos], type_=ARRAY(UUID_DE_LA_TABLA)
                            )
                        ),
                        c.lease_id == lease_id,
                    )
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        avisos = un_numero_esperando([a for a in avisos if a.id in nuestras], self.reloj())
        if not avisos:
            return 0
        vuelven = {
            str(a.user_id.value)
            for a in avisos
            if a.kind is PushKind.BADGE and a.status is OutboxStatus.PENDING
        }
        if vuelven:
            await self._session.execute(
                delete(push_outbox_table)
                .where(
                    NUMERO_QUE_ESPERA,
                    cast(c.user_id, String) == any_(_textos("vuelven", vuelven)),
                )
                .execution_options(synchronize_session=False)
            )
        filas = await self._session.execute(
            _DEVUELVE,
            {
                "ids": [a.id for a in avisos],
                "estados": [a.status.value for a in avisos],
                "intentos": [a.attempts for a in avisos],
                "tocan": [a.due_at for a in avisos],
                "terminan": [a.finished_at for a in avisos],
                "silencio": [a.quiet_held for a in avisos],
                "lease_id": lease_id,
            },
        )
        return len(filas.all())

    async def purga(self, antes: datetime) -> int:
        """Los terminados antes de `antes`, en lotes: ningún borrado enorme de una vez."""
        c = push_outbox_table.c
        borrados = 0
        while True:
            lote = (
                select(c.id)
                .where(c.status != OutboxStatus.PENDING.value, c.finished_at < antes)
                .limit(LOTE_DE_LA_PURGA)
            )
            resultado = await self._session.execute(
                delete(push_outbox_table)
                .where(c.id.in_(lote.scalar_subquery()))
                .execution_options(synchronize_session=False)
            )
            cuantos = filas_afectadas(resultado) or 0
            borrados += cuantos
            if cuantos < LOTE_DE_LA_PURGA:
                return borrados


def _sin_acoso(
    aviso: AvisoPush,
    ya_pedidas: set[tuple[UserId, UserId]],
    ya_avisadas: set[tuple[UserId, str, PushReason]],
) -> AvisoPush:
    """
    El aviso, o solo su número si ya sonó en las últimas 24 h uno igual: la solicitud
    de la misma persona, o la misma partida rápida con el mismo motivo. Apunta lo que
    suena, para que dos iguales en la misma llamada no suenen las dos.
    """
    if _es_solicitud(aviso):
        pareja = (aviso.user_id, aviso.actor_id)
        if pareja in ya_pedidas:
            return AvisoPush.numero(aviso.user_id)
        ya_pedidas.add(pareja)  # type: ignore[arg-type]
    clave = aviso.clave_por_partida
    if clave is not None:
        if clave in ya_avisadas:
            return AvisoPush.numero(aviso.user_id)
        ya_avisadas.add(clave)
    return aviso


def _es_solicitud(aviso: AvisoPush) -> bool:
    return aviso.reason is PushReason.FRIEND_REQUEST and aviso.actor_id is not None


def _fila(aviso: AvisoPush, ahora: datetime) -> dict:
    return {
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
        "quiet_held": False,
    }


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
