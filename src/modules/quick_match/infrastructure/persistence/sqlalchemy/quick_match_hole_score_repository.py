"""QuickMatchHoleScore Repository - SQLAlchemy Implementation."""

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.quick_match.domain.entities.quick_match_hole_score import QuickMatchHoleScore
from src.modules.quick_match.domain.repositories.quick_match_hole_score_repository_interface import (
    QuickMatchHoleScoreRepositoryInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_hole_score_id import (
    QuickMatchHoleScoreId,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.infrastructure.persistence.mappers.quick_match_mapper import (
    quick_match_hole_scores_table,
)


class SQLAlchemyQuickMatchHoleScoreRepository(QuickMatchHoleScoreRepositoryInterface):
    """Implementacion asincrona del repositorio de scores por hoyo con SQLAlchemy."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def add(self, hole_score: QuickMatchHoleScore) -> None:
        self._session.add(hole_score)

    async def update(self, hole_score: QuickMatchHoleScore) -> None:
        self._session.add(hole_score)

    async def find_by_id(self, hole_score_id: QuickMatchHoleScoreId) -> QuickMatchHoleScore | None:
        return await self._session.get(QuickMatchHoleScore, hole_score_id)

    async def find_by_match_hole_and_participant(
        self, quick_match_id: QuickMatchId, hole_number: int, participant_id: ParticipantId
    ) -> QuickMatchHoleScore | None:
        stmt = select(QuickMatchHoleScore).where(
            and_(
                QuickMatchHoleScore._quick_match_id == quick_match_id,
                QuickMatchHoleScore._hole_number == hole_number,
                QuickMatchHoleScore._participant_id == participant_id,
            )
        )
        result = await self._session.execute(stmt)
        return result.scalars().first()

    async def find_by_match(self, quick_match_id: QuickMatchId) -> list[QuickMatchHoleScore]:
        stmt = (
            select(QuickMatchHoleScore)
            .where(QuickMatchHoleScore._quick_match_id == quick_match_id)
            .order_by(QuickMatchHoleScore._hole_number.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def find_by_matches(
        self, quick_match_ids: list[QuickMatchId]
    ) -> list[QuickMatchHoleScore]:
        if not quick_match_ids:
            return []
        stmt = (
            select(QuickMatchHoleScore)
            .where(QuickMatchHoleScore._quick_match_id.in_(quick_match_ids))
            .order_by(QuickMatchHoleScore._hole_number.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def last_scored_hole(self, quick_match_id: QuickMatchId) -> int:
        tabla = quick_match_hole_scores_table.c
        stmt = select(func.max(tabla.hole_number)).where(tabla.quick_match_id == quick_match_id)
        return int((await self._session.execute(stmt)).scalar() or 0)

    async def reassign_participant(
        self, quick_match_id: QuickMatchId, from_id: ParticipantId, to_id: ParticipantId
    ) -> None:
        tabla = quick_match_hole_scores_table.c
        await self._session.execute(
            update(quick_match_hole_scores_table)
            .where(tabla.quick_match_id == quick_match_id, tabla.participant_id == from_id)
            .values(participant_id=to_id)
            # Sin sincronizar la sesión: quien llama no tiene cargados esos golpes
            .execution_options(synchronize_session=False)
        )

    async def played_holes(
        self, quick_match_ids: list[QuickMatchId]
    ) -> dict[tuple[QuickMatchId, ParticipantId], int]:
        if not quick_match_ids:
            return {}
        tabla = quick_match_hole_scores_table.c
        filas = await self._session.execute(
            select(tabla.quick_match_id, tabla.participant_id, func.count())
            .where(tabla.quick_match_id.in_(quick_match_ids))
            .group_by(tabla.quick_match_id, tabla.participant_id)
        )
        return {(fila[0], fila[1]): int(fila[2]) for fila in filas.all()}
