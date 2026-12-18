"""
SQLAlchemy Mapper de los compartidos (ADR-069).

Tabla `shares`: del enlace solo la huella (`fingerprint`, única); la instantánea en JSONB
con su versión dentro (vacía cuando el destino desaparece); las cuentas que salen en ella
en `player_ids` (índice GIN), solo para anonimizarlas al borrar una cuenta. El destino no
lleva clave ajena: puede ser un torneo, una franja o un partido, tablas distintas.
"""

import logging
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CHAR,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Table,
    TypeDecorator,
    Uuid,
    inspect,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.engine import Dialect

from src.modules.share.domain.entities.share import Share
from src.modules.share.domain.value_objects.instantanea import (
    Instantanea,
    InstantaneaInvalidaError,
)
from src.modules.share.domain.value_objects.share_id import ShareId
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.share.infrastructure.persistence.instantanea_en_json import de_json, en_json
from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.infrastructure.persistence.sqlalchemy.base import mapper_registry, metadata
from src.shared.infrastructure.persistence.sqlalchemy.tipos_de_id import tipo_de_id

logger = logging.getLogger(__name__)

ShareIdType = tipo_de_id(ShareId, columna="uuid")
ShareUserIdType = tipo_de_id(UserId)


class InstantaneaType(TypeDecorator):
    """
    La instantánea, en JSONB con su versión; None cuando se vació, como NULL de SQL (no el
    `null` de JSON): la CHECK de la tabla exige NULL exactamente cuando hay `gone_at`.
    """

    impl = JSONB(none_as_null=True)
    cache_ok = True

    def process_bind_param(self, value: Instantanea | None, dialect: Any) -> dict | None:
        return en_json(value) if value is not None else None

    def process_result_value(self, value: dict | None, dialect: Any) -> Instantanea | None:
        """Una que no se sabe leer sale vacía (como borrada): nunca tumba la petición."""
        if value is None:
            return None
        try:
            return de_json(value)
        except (InstantaneaInvalidaError, KeyError, TypeError):
            logger.warning("Snapshot of a share that cannot be read: shown as gone")
            return None


class CuentasType(TypeDecorator):
    """
    Las cuentas que salen en la imagen, en el orden de sus nombres y como texto (el formato
    de `users.id`); sin cuenta (o borrada), cadena vacía.
    """

    impl = ARRAY(String(36))
    cache_ok = True

    def process_bind_param(
        self, value: tuple[UserId | None, ...] | None, dialect: Any
    ) -> list[str]:
        return [str(u.value) if u is not None else "" for u in value or ()]

    def process_result_value(
        self, value: list[str] | None, dialect: Any
    ) -> tuple[UserId | None, ...]:
        return tuple(UserId(u) if u else None for u in value or ())


class EnumTolerante(TypeDecorator[StrEnum]):
    """
    Un tipo o un alcance como texto. Al leer, uno que esta versión no conoce (lo guardó una
    más nueva, antes de volver atrás sin `downgrade`) sale None: el compartido se trata como
    sin destino (página genérica) y el borrado de una cuenta no falla por él.
    """

    impl = String
    cache_ok = True

    def __init__(self, clase: type[StrEnum], largo: int) -> None:
        super().__init__(largo)
        self._clase = clase

    def process_bind_param(self, value: StrEnum | str | None, dialect: Dialect) -> str | None:
        return None if value is None else str(value)

    def process_result_value(self, value: str | None, dialect: Dialect) -> StrEnum | None:
        try:
            return self._clase(value) if value is not None else None
        except ValueError:
            return None


def _enum(clase: type, nombre: str, largo: int) -> Enum:
    return Enum(
        clase,
        native_enum=False,
        length=largo,
        values_callable=lambda valores: [v.value for v in valores],
        name=nombre,
        # Las CHECK van en la migración, como en el resto de tablas
        create_constraint=False,
    )


shares_table = Table(
    "shares",
    metadata,
    Column("id", ShareIdType, primary_key=True),
    Column("fingerprint", CHAR(64), nullable=False, unique=True),
    Column("kind", EnumTolerante(ShareKind, 20), nullable=False),
    Column("scope", EnumTolerante(ShareScope, 20), nullable=False),
    Column("target_id", Uuid(as_uuid=True), nullable=False),
    Column(
        "shared_by",
        ShareUserIdType,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("theme", _enum(Theme, "share_theme", 5), nullable=False),
    Column("language", _enum(Language, "share_language", 2), nullable=False),
    Column("time_zone", String(64), nullable=False),
    Column("snapshot", InstantaneaType, nullable=True),
    Column("player_ids", CuentasType, nullable=False),
    Column("created_at", DateTime, nullable=False),
    Column("gone_at", DateTime, nullable=True),
    # El presupuesto: los de una cuenta en las últimas 24 h
    Index("ix_shares_shared_by_created_at", "shared_by", "created_at"),
    # Los de un destino que desaparece
    Index("ix_shares_scope_target", "scope", "target_id"),
    # Las instantáneas donde sale una cuenta que se borra
    Index("ix_shares_player_ids", "player_ids", postgresql_using="gin"),
)


def start_share_mappers() -> None:
    """Mapea Share a su tabla. Idempotente (`inspect(..., raiseerr=False)`, BE #179)."""
    if inspect(Share, raiseerr=False) is None:
        c = shares_table.c
        mapper_registry.map_imperatively(
            Share,
            shares_table,
            properties={
                "huella": c.fingerprint,
                "idioma": c.language,
                "zona": c.time_zone,
                "instantanea": c.snapshot,
            },
        )
