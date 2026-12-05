"""
Las aperturas de la anotación ya avisadas al móvil, en Postgres (ADR-063).

La tabla `round_opening_notices`: una fila por ronda y hora de apertura, con clave
primaria compuesta. Apuntarla es un INSERT ... ON CONFLICT DO NOTHING: de dos procesos
(o dos vueltas tras un reinicio) solo uno la apunta, y solo ese avisa. Cuelga de
`rounds` en cascada: una ronda borrada se lleva sus marcas.
"""

from collections.abc import Collection
from datetime import date, datetime

from sqlalchemy import Column, DateTime, ForeignKey, Table, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.competition.application.ports.aperturas_avisadas_port import (
    IAperturasAvisadas,
)
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.value_objects.competition_status import SE_JUEGA
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.competition.domain.value_objects.round_status import RoundStatus
from src.modules.competition.infrastructure.persistence.sqlalchemy.mappers import (
    RoundIdDecorator,
    competitions_table,
    rounds_table,
)
from src.shared.infrastructure.persistence.filas_afectadas import filas_afectadas
from src.shared.infrastructure.persistence.sqlalchemy.base import metadata

round_opening_notices_table = Table(
    "round_opening_notices",
    metadata,
    Column(
        "round_id",
        RoundIdDecorator,
        ForeignKey("rounds.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    # La hora de apertura avisada, en UTC y sin zona: si la ronda cambia de hora, la
    # nueva es otra apertura
    Column("opens_at", DateTime, primary_key=True),
    Column("notified_at", DateTime, nullable=False),
)

# Las sesiones Ryder que pueden abrir: programadas o en juego. Las franjas de stroke
# play abren por sus partidas, sea cual sea el estado de la ronda (se crean en
# PENDING_TEAMS y ahí se quedan), como las cuenta el número del icono
_PUEDEN_ABRIR = [RoundStatus.SCHEDULED, RoundStatus.IN_PROGRESS]


class SQLAlchemyAperturasAvisadas(IAperturasAvisadas):
    """Sobre la sesión (y la transacción) abierta."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def rondas_entre(self, desde: date, hasta: date) -> list[Round]:
        consulta = (
            select(Round)
            .join(competitions_table, competitions_table.c.id == rounds_table.c.competition_id)
            .where(
                rounds_table.c.round_date.between(desde, hasta),
                or_(
                    rounds_table.c.status.in_(_PUEDEN_ABRIR),
                    # Con hoja de salidas: una franja (NULL o JSON null en las sesiones)
                    func.jsonb_typeof(rounds_table.c.tee_sheet) == "object",
                ),
                competitions_table.c.status.in_([estado.value for estado in SE_JUEGA]),
            )
            .order_by(rounds_table.c.round_date, rounds_table.c.id)
        )
        return list((await self._session.scalars(consulta)).all())

    async def marca(
        self, aperturas: Collection[tuple[RoundId, datetime]], ahora: datetime
    ) -> set[tuple[RoundId, datetime]]:
        if not aperturas:
            return set()
        tabla = round_opening_notices_table.c
        # Todas en una sentencia (un VALUES de las que tocan esta vuelta, pocas)
        alta = (
            insert(round_opening_notices_table)
            .values(
                [
                    {"round_id": round_id, "opens_at": abre, "notified_at": ahora}
                    for round_id, abre in sorted(aperturas, key=lambda a: (str(a[0]), a[1]))
                ]
            )
            .on_conflict_do_nothing()
            .returning(tabla.round_id, tabla.opens_at)
        )
        return {(f.round_id, f.opens_at) for f in await self._session.execute(alta)}

    async def purga(self, antes: datetime) -> int:
        resultado = await self._session.execute(
            delete(round_opening_notices_table)
            .where(round_opening_notices_table.c.opens_at < antes)
            .execution_options(synchronize_session=False)
        )
        return filas_afectadas(resultado) or 0
