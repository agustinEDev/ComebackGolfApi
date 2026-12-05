"""
La tabla `push_outbox` (ADR-063): la cola de avisos al móvil.

Cada fila nace en la transacción de lo que la causa y la vacía la tarea de envío. Cuelga
de `users` con borrado en cascada: una cuenta que se borra no deja avisos por enviar. No
hay entidad mapeada: el repositorio lee y escribe la tabla y devuelve `AvisoEnCola`.
"""

from sqlalchemy import (
    UUID,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Index,
    Integer,
    String,
    Table,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.infrastructure.persistence.sqlalchemy.base import metadata
from src.shared.infrastructure.persistence.sqlalchemy.tipos_de_id import tipo_de_id

OutboxUserIdDecorator = tipo_de_id(UserId)

# El número del icono que espera sin reclamar: uno por usuario como mucho
NUMERO_QUE_ESPERA = text("kind = 'BADGE' AND status = 'PENDING' AND lease_id IS NULL")

push_outbox_table = Table(
    "push_outbox",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    # Sin clave ajena a `users` (ADR-063): con ella, encolar tomaba FOR KEY SHARE sobre la
    # cuenta tras bloquear la causa, y el borrado de la cuenta (cuenta y luego sus
    # invitaciones) se cruzaba con él. Sus filas las borra la anonimización
    Column("user_id", OutboxUserIdDecorator, nullable=False),
    Column("kind", String(10), nullable=False),
    # El motivo de una ALERT (su texto); NULL en un BADGE
    Column("reason", String(40), nullable=True),
    # Solo los datos del texto y la ruta, de una lista cerrada (AvisoPush)
    Column("params", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    # Quien lo causó, para los bloqueos y su nombre en el texto; sin clave ajena: su
    # cuenta puede irse y el aviso sigue valiendo
    Column("actor_id", String(36), nullable=True),
    Column("group_key", String(80), nullable=True),
    Column("status", String(10), nullable=False),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("due_at", DateTime, nullable=False),
    Column("lease_id", UUID(as_uuid=True), nullable=True),
    Column("leased_until", DateTime, nullable=True),
    Column("created_at", DateTime, nullable=False),
    Column("finished_at", DateTime, nullable=True),
    # De dónde sale una alerta (un evento de Actividad, una solicitud de amistad): si ya
    # no está al enviarla, no suena
    Column("source_kind", String(20), nullable=True),
    Column("source_id", String(36), nullable=True),
    # Aplazada por las horas de silencio: sale a las 08:00 aunque tenga más de 12 h
    Column("quiet_held", Boolean, nullable=False, server_default=false()),
    # Las de la migración e7b1c3d5f9a2, también aquí: los tests ven lo mismo que producción
    CheckConstraint("kind IN ('ALERT', 'BADGE')", name="ck_push_outbox_kind"),
    CheckConstraint("status IN ('PENDING', 'SENT', 'DROPPED')", name="ck_push_outbox_status"),
    CheckConstraint(
        "(kind = 'ALERT' AND reason IS NOT NULL) OR (kind = 'BADGE' AND reason IS NULL)",
        name="ck_push_outbox_reason",
    ),
    # La cascada desde la cuenta
    Index("ix_push_outbox_user_id", "user_id"),
    # Un solo número esperando por usuario: los que llegan se juntan en él al encolar
    Index(
        "uq_push_outbox_waiting_badge",
        "user_id",
        unique=True,
        postgresql_where=NUMERO_QUE_ESPERA,
    ),
    # Lo que la vuelta reclama: los pendientes por su hora
    Index(
        "ix_push_outbox_pending_due",
        "due_at",
        postgresql_where=text("status = 'PENDING'"),
    ),
    # El último enviado de un grupo («se ha apuntado» de una competición)
    Index(
        "ix_push_outbox_group_sent",
        "user_id",
        "group_key",
        "finished_at",
        postgresql_where=text("status = 'SENT' AND group_key IS NOT NULL"),
    ),
    # La purga de los terminados
    Index(
        "ix_push_outbox_finished",
        "finished_at",
        postgresql_where=text("status <> 'PENDING'"),
    ),
)
