"""La cola de avisos al móvil en memoria, para los tests unitarios (ADR-063)."""

from collections.abc import Collection, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

from src.modules.user.domain.entities.aviso_en_cola import AvisoEnCola, OutboxStatus
from src.modules.user.domain.repositories.push_outbox_repository_interface import (
    PushOutboxRepositoryInterface,
)
from src.modules.user.domain.value_objects.aviso_push import AvisoPush, PushKind
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


class InMemoryPushOutboxRepository(PushOutboxRepositoryInterface):
    """
    Como la tabla. Quién tiene tokens y qué parejas están bloqueadas se le dice
    (`con_tokens`, `bloqueos`): en la base de datos lo mira en sus tablas.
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

    async def encola(self, avisos: Sequence[AvisoPush], ahora: datetime | None = None) -> int:
        ahora = ahora or ahora_utc_sin_zona()
        cuantos = 0
        for aviso in avisos:
            if aviso.user_id not in self.con_tokens:
                continue
            if aviso.actor_id and frozenset((aviso.user_id, aviso.actor_id)) in self.bloqueos:
                continue
            if aviso.kind is PushKind.BADGE and any(
                f.user_id == aviso.user_id
                and f.kind is PushKind.BADGE
                and f.status is OutboxStatus.PENDING
                and f.lease_id is None
                for f in self.filas.values()
            ):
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
            )
            self.filas[fila.id] = fila
            cuantos += 1
        return cuantos

    async def reclama(
        self, ahora: datetime, hasta: datetime, limite: int
    ) -> tuple[UUID, list[AvisoEnCola]]:
        lease_id = uuid4()
        libres = sorted(
            (
                f
                for f in self.filas.values()
                if f.status is OutboxStatus.PENDING
                and f.due_at <= ahora
                and (f.lease_id is None or self._leased_until[f.id] < ahora)
            ),
            key=lambda f: (f.due_at, str(f.id)),
        )[:limite]
        for fila in libres:
            fila.lease_id = lease_id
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
        guardados = 0
        for aviso in avisos:
            fila = self.filas.get(aviso.id)
            if fila is None or fila.lease_id != lease_id:
                continue
            self.filas[aviso.id] = replace(aviso, lease_id=None)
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
