"""
Entidad: un aviso al móvil en la cola de envío (`push_outbox`, ADR-063).

Nace en la misma transacción que lo que lo causa y lo envía la tarea periódica. Mientras
una vuelta lo tiene reclamado (`lease_id` hasta `leased_until`), ninguna otra lo toca.
Al acabar queda enviado, descartado o pendiente para más tarde:

- **Enviado**: llegó a algún dispositivo, o no había a cuál (sin tokens no hay nada que
  reintentar).
- **Un fallo**: se reintenta a los 30 s, a los 2 min y a los 10 min (y a los 10 min otra
  vez); al quinto se descarta: una alerta de hace media hora ya es ruido.
- **Aplazado**: las horas de silencio o la agrupación lo dejan para luego. No es un
  fallo: no suma intento.
- **Caducado**: una alerta de hace más de 12 h ya es ruido y no sale (decisión del dueño),
  salvo la que aplazaron las horas de silencio, que sale a las 08:00. El número sale
  siempre: se calcula al enviar.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from ..value_objects.aviso_push import PushKind, PushReason, PushSource
from ..value_objects.user_id import UserId

# Las esperas tras cada fallo: tras el 1.º, 30 s; tras el 2.º, 2 min; tras el 3.º y el
# 4.º, 10 min. El 5.º lo descarta
ESPERAS_TRAS_UN_FALLO = (
    timedelta(seconds=30),
    timedelta(minutes=2),
    timedelta(minutes=10),
    timedelta(minutes=10),
)
MAXIMO_DE_FALLOS = 5
CADUCIDAD_DE_UNA_ALERTA = timedelta(hours=12)


class OutboxStatus(StrEnum):
    """Dónde está un aviso de la cola."""

    PENDING = "PENDING"
    SENT = "SENT"
    DROPPED = "DROPPED"


@dataclass
class AvisoEnCola:
    """Una fila de la cola, tal como la lee y la deja el envío."""

    id: UUID
    user_id: UserId
    kind: PushKind
    reason: PushReason | None
    params: Mapping[str, str]
    actor_id: UserId | None
    group_key: str | None
    created_at: datetime
    due_at: datetime
    attempts: int = 0
    status: OutboxStatus = OutboxStatus.PENDING
    finished_at: datetime | None = None
    lease_id: UUID | None = field(default=None, repr=False)
    # La aplazaron las horas de silencio: no caduca
    quiet_held: bool = False
    # De dónde sale una alerta (si ya no está, no suena)
    source_kind: PushSource | None = None
    source_id: str | None = None
    # Hasta cuándo es de la vuelta que lo reclamó
    leased_until: datetime | None = field(default=None, repr=False)

    @property
    def es_alerta(self) -> bool:
        return self.kind is PushKind.ALERT

    def enviado(self, ahora: datetime) -> None:
        """Llegó (o no había a quién mandarlo): fuera de la cola."""
        self.status = OutboxStatus.SENT
        self.finished_at = ahora

    def descartado(self, ahora: datetime) -> None:
        """No se manda nunca: fuera de la cola sin haber llegado."""
        self.status = OutboxStatus.DROPPED
        self.finished_at = ahora

    def fallido(self, ahora: datetime) -> None:
        """Un intento fallido más: la siguiente espera o, al quinto, descartado."""
        self.attempts += 1
        if self.attempts >= MAXIMO_DE_FALLOS:
            self.descartado(ahora)
            return
        self.due_at = ahora + ESPERAS_TRAS_UN_FALLO[self.attempts - 1]

    def aplazado(self, hasta: datetime) -> None:
        """Para más tarde (agrupación), sin contar como fallo."""
        self.due_at = hasta

    def aplazado_por_silencio(self, hasta: datetime) -> None:
        """Para las 08:00: sin contar como fallo y sin caducar por el camino."""
        self.due_at = hasta
        self.quiet_held = True

    @property
    def motivo(self) -> PushReason:
        """El motivo de una alerta (siempre lo tiene: lo exige el aviso)."""
        if self.reason is None:
            raise ValueError("a BADGE has no reason")
        return self.reason

    @property
    def caduca(self) -> datetime:
        """Cuándo deja de tener sentido que suene: 12 h después de encolarse."""
        return self.created_at + CADUCIDAD_DE_UNA_ALERTA

    def caducado(self, ahora: datetime) -> bool:
        """Una alerta de hace más de 12 h que no aplazó el silencio: ya no sale."""
        return (
            self.es_alerta
            and not self.quiet_held
            and self.created_at < ahora - CADUCIDAD_DE_UNA_ALERTA
        )


def un_numero_esperando(avisos: list["AvisoEnCola"], ahora: datetime) -> list["AvisoEnCola"]:
    """
    De los avisos que se devuelven, como mucho un número de cada usuario vuelve a esperar
    (la cola solo admite uno sin reclamar): el que antes toca; los demás quedan
    descartados (ese número lo cubre el que espera, que se calcula al enviar).
    """
    esperan: dict[UserId, AvisoEnCola] = {}
    for aviso in sorted(avisos, key=lambda a: (a.due_at, str(a.id))):
        if aviso.kind is not PushKind.BADGE or aviso.status is not OutboxStatus.PENDING:
            continue
        if aviso.user_id in esperan:
            aviso.descartado(ahora)
        else:
            esperan[aviso.user_id] = aviso
    return avisos
