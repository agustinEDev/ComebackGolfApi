"""
SQLAlchemy Mapper de los enlaces de invitación (ADR-066).

Tabla `invite_links`: uno vivo por destino como mucho (índice único parcial sobre los no
anulados). Sin nada secreto: el token se recalcula con la clave del servidor. El destino
no lleva clave ajena (puede ser un torneo o una partida rápida, tablas distintas).
"""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Table,
    Uuid,
    inspect,
    text,
)

from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.infrastructure.persistence.sqlalchemy.base import mapper_registry, metadata
from src.shared.infrastructure.persistence.sqlalchemy.tipos_de_id import tipo_de_id

InviteLinkIdType = tipo_de_id(InviteLinkId, columna="uuid")
InviteLinkUserIdType = tipo_de_id(UserId)

# Los predicados de los dos índices únicos parciales: `ON CONFLICT` los repite tal cual
GRUPO_VIVO = "revoked_at IS NULL AND personal_for IS NULL"
PERSONAL_VIVO = "revoked_at IS NULL AND personal_for IS NOT NULL"

invite_links_table = Table(
    "invite_links",
    metadata,
    Column("id", InviteLinkIdType, primary_key=True),
    Column(
        "target_kind",
        Enum(
            InviteTargetKind,
            native_enum=False,
            length=20,
            values_callable=lambda kinds: [k.value for k in kinds],
            name="invite_target_kind",
        ),
        nullable=False,
    ),
    Column("target_id", Uuid(as_uuid=True), nullable=False),
    Column(
        "created_by",
        InviteLinkUserIdType,
        # Sin su creador, su enlace no deja entrar a nadie
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("created_at", DateTime, nullable=False),
    Column("revoked_at", DateTime, nullable=True),
    # El organizador aprueba cada entrada (solo torneos); apagado si no se dice
    Column("requires_approval", Boolean, nullable=False, server_default=text("false")),
    # El hueco de una partida para el que es el enlace personal (ADR-067); nulo, de grupo
    Column("personal_for", Uuid(as_uuid=True), nullable=True),
    # Un personal se gasta con el primero que entra; su cuenta borrada no lo devuelve
    Column("used_at", DateTime, nullable=True),
    Column(
        "used_by",
        InviteLinkUserIdType,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    # Uno de grupo vivo por destino: «sacar otro» anula el de antes en la misma transacción
    Index(
        "uq_invite_links_live_target",
        "target_kind",
        "target_id",
        unique=True,
        postgresql_where=text(GRUPO_VIVO),
    ),
    # Y uno personal vivo por hueco (ADR-067)
    Index(
        "uq_invite_links_live_personal",
        "target_kind",
        "target_id",
        "personal_for",
        unique=True,
        postgresql_where=text(PERSONAL_VIVO),
    ),
    Index("ix_invite_links_created_by", "created_by"),
    # Borrar una cuenta pone a nulo los que gastó (ADR-067)
    Index("ix_invite_links_used_by", "used_by", postgresql_where=text("used_by IS NOT NULL")),
    # El último de un destino (`last_for_target`): del que se hereda la aprobación
    Index("ix_invite_links_target_created_at", "target_kind", "target_id", "created_at"),
)


def start_invite_link_mappers() -> None:
    """Mapea InviteLink a su tabla. Idempotente (`inspect(..., raiseerr=False)`, BE #179)."""
    if inspect(InviteLink, raiseerr=False) is None:
        mapper_registry.map_imperatively(
            InviteLink,
            invite_links_table,
            properties={
                "_id": invite_links_table.c.id,
                "_target_kind": invite_links_table.c.target_kind,
                "_target_id": invite_links_table.c.target_id,
                "_created_by": invite_links_table.c.created_by,
                "_created_at": invite_links_table.c.created_at,
                "_revoked_at": invite_links_table.c.revoked_at,
                "_requires_approval": invite_links_table.c.requires_approval,
                "_personal_for": invite_links_table.c.personal_for,
                "_used_at": invite_links_table.c.used_at,
                "_used_by": invite_links_table.c.used_by,
            },
        )
