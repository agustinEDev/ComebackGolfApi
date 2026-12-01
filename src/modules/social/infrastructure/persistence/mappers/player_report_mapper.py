"""
SQLAlchemy Mapper para PlayerReport (modulo Social, 1 dic 2026).

Tabla:
- player_reports
"""

import uuid

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, String, Table, inspect
from sqlalchemy.types import TypeDecorator

from src.modules.social.domain.entities.player_report import MAX_DETAILS_LENGTH, PlayerReport
from src.modules.social.domain.value_objects.player_report_id import PlayerReportId
from src.modules.social.domain.value_objects.report_reason import ReportReason
from src.modules.social.infrastructure.persistence.mappers.friendship_mapper import (
    SocialUserIdType,
)
from src.shared.infrastructure.persistence.sqlalchemy.base import mapper_registry, metadata
from src.shared.infrastructure.persistence.sqlalchemy.tipos_de_id import tipo_de_id

PlayerReportIdType = tipo_de_id(PlayerReportId, columna="uuid")

# Los nombres de las dos claves ajenas, los mismos que en la migración d9f3b7a5c2e1: el
# repositorio los mira para saber cuál de las dos cuentas falta al guardar
FK_DE_QUIEN_DENUNCIA = "fk_player_reports_reporter_id_users"
FK_DEL_DENUNCIADO = "fk_player_reports_reported_id_users"


class ReportReasonType(TypeDecorator[ReportReason]):
    """El motivo como texto en la BD y como ReportReason en el dominio."""

    impl = String(30)
    cache_ok = True

    def process_bind_param(self, value: ReportReason | str | None, dialect) -> str | None:
        """Del valor del dominio a la columna."""
        return None if value is None else ReportReason(value).value

    def process_result_value(self, value: str | None, dialect) -> ReportReason | None:
        """De la columna al valor del dominio."""
        return None if value is None else ReportReason(value)


player_reports_table = Table(
    "player_reports",
    metadata,
    Column("id", PlayerReportIdType, primary_key=True, default=uuid.uuid4),
    # Las dos cuentas: si se borra una, sus denuncias (hechas o recibidas) se van con ella
    Column(
        "reporter_id",
        SocialUserIdType,
        ForeignKey("users.id", ondelete="CASCADE", name=FK_DE_QUIEN_DENUNCIA),
        nullable=False,
    ),
    Column(
        "reported_id",
        SocialUserIdType,
        ForeignKey("users.id", ondelete="CASCADE", name=FK_DEL_DENUNCIADO),
        nullable=False,
    ),
    Column("reason", ReportReasonType(), nullable=False),
    Column("details", String(MAX_DETAILS_LENGTH), nullable=True),
    Column("created_at", DateTime, nullable=False),
    # Si salió el aviso al buzón de la app: la segunda del mismo al mismo en 24 h, no
    Column("notified", Boolean, nullable=False, default=False, server_default="false"),
    # Si el aviso falló, cuándo: una fallida no calla a la siguiente, y una sin avisar ni
    # fallida de hace unos minutos es que su aviso aún está saliendo
    Column("notice_failed_at", DateTime, nullable=True),
    # Si no avisó a propósito, por otra del mismo al mismo: nunca cuenta como «saliendo»
    Column("notice_skipped", Boolean, nullable=False, default=False, server_default="false"),
    # El tope diario y la repetida se preguntan siempre por quien denuncia y desde cuándo
    Index("ix_player_reports_reporter_created", "reporter_id", "created_at"),
    # El borrado en cascada de la cuenta denunciada, y lo que recibe un jugador
    Index("ix_player_reports_reported_id", "reported_id"),
)


def start_player_report_mappers() -> None:
    """Inicia el mapeo de PlayerReport. Idempotente (ver BE #179)."""
    if inspect(PlayerReport, raiseerr=False) is None:
        mapper_registry.map_imperatively(
            PlayerReport,
            player_reports_table,
            properties={
                "_id": player_reports_table.c.id,
                "_reporter_id": player_reports_table.c.reporter_id,
                "_reported_id": player_reports_table.c.reported_id,
                "_reason": player_reports_table.c.reason,
                "_details": player_reports_table.c.details,
                "_created_at": player_reports_table.c.created_at,
                "_notified": player_reports_table.c.notified,
                "_notice_failed_at": player_reports_table.c.notice_failed_at,
                "_notice_skipped": player_reports_table.c.notice_skipped,
            },
        )
