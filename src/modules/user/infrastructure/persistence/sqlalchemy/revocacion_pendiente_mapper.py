"""
Mapeo de RevocacionPendiente a `apple_revocations_pending` (ADR-060).

La tabla no tiene clave ajena a `users`: se encola cuando la cuenta ya está
desvinculada o borrada, y la revocación tiene que sobrevivirla.
"""

from sqlalchemy import UUID, Column, DateTime, Integer, String, Table, Text, inspect
from sqlalchemy.exc import NoInspectionAvailable

from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.shared.infrastructure.persistence.sqlalchemy.base import mapper_registry, metadata

apple_revocations_pending_table = Table(
    "apple_revocations_pending",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    # Cifrado (AES-GCM): nunca el token en claro
    Column("token_cifrado", Text, nullable=False),
    Column("client_id", String(255), nullable=False),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("last_error_at", DateTime, nullable=True),
    Column("created_at", DateTime, nullable=False),
    # Cuándo toca el siguiente intento; NULL: ya (migración f6c2a8d4b1e3)
    Column("next_attempt_at", DateTime, nullable=True),
    # El `sub` de Apple del token: vuelto a vincular, no se revoca (migración a7d3e9f1c5b2)
    Column("provider_user_id", String(255), nullable=True),
)


def start_revocacion_pendiente_mappers() -> None:
    """Mapea RevocacionPendiente a su tabla. Idempotente."""
    try:
        inspect(RevocacionPendiente)
    except NoInspectionAvailable:
        mapper_registry.map_imperatively(
            RevocacionPendiente,
            apple_revocations_pending_table,
            properties={
                "_id": apple_revocations_pending_table.c.id,
                "_token_cifrado": apple_revocations_pending_table.c.token_cifrado,
                "_client_id": apple_revocations_pending_table.c.client_id,
                "_attempts": apple_revocations_pending_table.c.attempts,
                "_last_error_at": apple_revocations_pending_table.c.last_error_at,
                "_created_at": apple_revocations_pending_table.c.created_at,
                "_next_attempt_at": apple_revocations_pending_table.c.next_attempt_at,
                "_subject": apple_revocations_pending_table.c.provider_user_id,
            },
        )
