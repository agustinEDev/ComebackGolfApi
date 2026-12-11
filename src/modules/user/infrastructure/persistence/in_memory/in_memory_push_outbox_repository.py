"""La cola de avisos al móvil en memoria, para los tests unitarios (ADR-063)."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

from src.modules.user.domain.entities.aviso_en_cola import (
    AvisoEnCola,
    OutboxStatus,
    un_numero_esperando,
)
from src.modules.user.domain.repositories.push_outbox_repository_interface import (
    PushOutboxRepositoryInterface,
)
from src.modules.user.domain.value_objects.aviso_push import (
    VENTANA_DE_LAS_SOLICITUDES,
    AvisoPush,
    PushKind,
    PushReason,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


class InMemoryPushOutboxRepository(PushOutboxRepositoryInterface):
    """
    Como la tabla. Quién tiene tokens y qué parejas están bloqueadas se le dice
    (`con_tokens`, `bloqueos`): en la base de datos lo dicen sus tablas y el módulo social.
    `reloj` es la hora con la que se encola (los tests la cambian).
    """

    def __init__(
        self,
        con_tokens: set[UserId] | None = None,
        bloqueos: set[frozenset[UserId]] | None = None,
    ):
        self.con_tokens = con_tokens if con_tokens is not None else set()
        self.bloqueos = bloqueos if bloqueos is not None else set()
        self.filas: dict[UUID, AvisoEnCola] = {}
        self._leased_until: dict[UUID, datetime] = {}
        self.reloj = ahora_utc_sin_zona

    def _numero_que_espera(self, user_id: UserId) -> AvisoEnCola | None:
        return next(
            (
                f
                for f in self.filas.values()
                if f.user_id == user_id
                and f.kind is PushKind.BADGE
                and f.status is OutboxStatus.PENDING
                and f.lease_id is None
            ),
            None,
        )

    def _ya_pedida(self, aviso: AvisoPush, desde: datetime) -> bool:
        return any(
            f.reason is PushReason.FRIEND_REQUEST
            and f.user_id == aviso.user_id
            and f.actor_id == aviso.actor_id
            and f.created_at >= desde
            for f in self.filas.values()
        )

    async def encola(self, avisos: Sequence[AvisoPush]) -> int:
        ahora = self.reloj()
        cuantos = 0
        for original in avisos:
            aviso = original
            if aviso.user_id not in self.con_tokens:
                continue
            if aviso.actor_id and frozenset((aviso.user_id, aviso.actor_id)) in self.bloqueos:
                continue
            if (
                aviso.reason is PushReason.FRIEND_REQUEST
                and aviso.actor_id is not None
                and self._ya_pedida(aviso, ahora - VENTANA_DE_LAS_SOLICITUDES)
            ):
                aviso = AvisoPush.numero(aviso.user_id)
            if aviso.kind is PushKind.BADGE and (espera := self._numero_que_espera(aviso.user_id)):
                # Uno por usuario: el que llega se junta en el que espera
                espera.due_at = ahora
                cuantos += 1
                continue
            fila = AvisoEnCola(
                id=uuid4(),
                user_id=aviso.user_id,
                kind=aviso.kind,
                reason=aviso.reason,
                params=dict(aviso.params),
                actor_id=aviso.actor_id,
                group_key=aviso.group_key,
                created_at=ahora,
                due_at=ahora,
                source_kind=aviso.source_kind,
                source_id=aviso.source_id,
            )
            self.filas[fila.id] = fila
            cuantos += 1
        return cuantos

    async def traslada_origenes(self, de_a: Mapping[str, str]) -> None:
        for fila in self.filas.values():
            origen = fila.source_id
            if fila.status is OutboxStatus.PENDING and origen is not None and origen in de_a:
                fila.source_id = de_a[origen]

    async def sustituye_alertas(self, de_a: Mapping[str, AvisoPush]) -> None:
        for fila in self.filas.values():
            nueva = de_a.get(fila.source_id) if fila.source_id is not None else None
            if fila.status is OutboxStatus.PENDING and nueva is not None:
                fila.reason = nueva.reason
                fila.params = dict(nueva.params)
                fila.actor_id = nueva.actor_id
                fila.group_key = nueva.group_key
                fila.source_id = nueva.source_id

    async def reclama(
        self, ahora: datetime, hasta: datetime, limite: int
    ) -> tuple[UUID, list[AvisoEnCola]]:
        lease_id = uuid4()
        tocan = [
            f
            for f in self.filas.values()
            if f.status is OutboxStatus.PENDING
            and f.due_at <= ahora
            and (f.lease_id is None or self._leased_until[f.id] < ahora)
        ]
        # Usuarios enteros: primero los que tienen alguna alerta, luego los que más esperan
        primero: dict[UserId, datetime] = {}
        con_alerta: set[UserId] = set()
        for f in tocan:
            primero[f.user_id] = min(primero.get(f.user_id, f.due_at), f.due_at)
            if f.es_alerta:
                con_alerta.add(f.user_id)
        elegidos = set(
            sorted(primero, key=lambda u: (u not in con_alerta, primero[u], str(u.value)))[:limite]
        )
        libres = sorted(
            (f for f in tocan if f.user_id in elegidos), key=lambda f: (f.due_at, str(f.id))
        )
        for fila in libres:
            fila.lease_id = lease_id
            fila.leased_until = hasta
            self._leased_until[fila.id] = hasta
        # Copias: como las filas leídas de la base, cambiarlas no cambia la cola
        return lease_id, [replace(f) for f in libres]

    async def enviados_desde(
        self, grupos: Collection[tuple[UserId, str]], desde: datetime
    ) -> dict[tuple[UserId, str], datetime]:
        ultimos: dict[tuple[UserId, str], datetime] = {}
        for f in self.filas.values():
            clave = (f.user_id, f.group_key or "")
            if (
                f.status is OutboxStatus.SENT
                and clave in grupos
                and f.finished_at is not None
                and f.finished_at >= desde
            ):
                ultimos[clave] = max(ultimos.get(clave, f.finished_at), f.finished_at)
        return ultimos

    async def devuelve(self, avisos: Sequence[AvisoEnCola], lease_id: UUID) -> int:
        # Solo los que siguen siendo de esta vuelta; y un número esperando por usuario
        avisos = un_numero_esperando(
            [a for a in avisos if (f := self.filas.get(a.id)) and f.lease_id == lease_id],
            self.reloj(),
        )
        guardados = 0
        for aviso in avisos:
            # Un número que vuelve a esperar ocupa el sitio del que llegó mientras tanto
            if aviso.kind is PushKind.BADGE and aviso.status is OutboxStatus.PENDING:
                espera = self._numero_que_espera(aviso.user_id)
                if espera is not None and espera.id != aviso.id:
                    del self.filas[espera.id]
            fila = self.filas.get(aviso.id)
            if fila is None or fila.lease_id != lease_id:
                continue
            self.filas[aviso.id] = replace(aviso, lease_id=None, leased_until=None)
            self._leased_until.pop(aviso.id, None)
            guardados += 1
        return guardados

    async def purga(self, antes: datetime) -> int:
        viejas = [
            i
            for i, f in self.filas.items()
            if f.status is not OutboxStatus.PENDING and f.finished_at and f.finished_at < antes
        ]
        for i in viejas:
            del self.filas[i]
        return len(viejas)
