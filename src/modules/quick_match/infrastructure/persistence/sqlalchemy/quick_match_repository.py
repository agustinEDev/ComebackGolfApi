"""QuickMatch Repository - SQLAlchemy Implementation."""

from sqlalchemy import ColumnElement, and_, cast, func, not_, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.repositories.quick_match_repository_interface import (
    DuplicateQuickMatchIdError,
    QuickMatchRepositoryInterface,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.quick_match.infrastructure.persistence.mappers.quick_match_mapper import (
    quick_matches_table,
)
from src.modules.user.domain.value_objects.user_id import UserId


class SQLAlchemyQuickMatchRepository(QuickMatchRepositoryInterface):
    """Implementacion asincrona del repositorio de partidas rapidas con SQLAlchemy."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def add(self, quick_match: QuickMatch) -> None:
        self._session.add(quick_match)
        # Escrita ya: si otra petición guardó antes una con el mismo id (el de la web), se
        # sabe aquí y con su error, no en un commit o un autoflush posterior
        try:
            await self._session.flush([quick_match])
        except IntegrityError as e:
            if "quick_matches_pkey" in str(e.orig):
                raise DuplicateQuickMatchIdError(str(quick_match.id.value)) from e
            raise

    async def update(self, quick_match: QuickMatch) -> None:
        self._session.add(quick_match)
        # QuickMatchParticipant.__eq__ compares only participant_id (by domain design,
        # for stable identity across list ops) — so SQLAlchemy's default dirty-check
        # on the `participants` JSONB column (list equality via `==`) can't see a
        # same-length list where only e.g. custom_handicap changed on one entry, and
        # silently skips writing it. Force it into every UPDATE regardless.
        flag_modified(quick_match, "_participants")

    async def delete(self, quick_match: QuickMatch) -> None:
        # Los golpes no hay que borrarlos aqui: `quick_match_hole_scores` cae
        # con la partida por su ON DELETE CASCADE
        fila = await self._session.get(QuickMatch, quick_match.id)
        if fila is not None:
            await self._session.delete(fila)

    async def find_by_id(self, quick_match_id: QuickMatchId) -> QuickMatch | None:
        return await self._session.get(QuickMatch, quick_match_id)

    async def find_by_ids(self, quick_match_ids: list[QuickMatchId]) -> list[QuickMatch]:
        if not quick_match_ids:
            return []
        stmt = select(QuickMatch).where(QuickMatch._id.in_(list(set(quick_match_ids))))
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def find_by_id_for_update(self, quick_match_id: QuickMatchId) -> QuickMatch | None:
        return await self._session.get(
            QuickMatch, quick_match_id, with_for_update=True, populate_existing=True
        )

    def _participant_filter(self, user_id: UserId):
        return quick_matches_table.c.participants.op("@>")(
            cast([{"user_id": str(user_id.value)}], JSONB)
        )

    def _not_hidden_filter(self, user_id: UserId):
        """Excluye partidas que el propio usuario ha ocultado de su historial (ver hide_for())."""
        return ~quick_matches_table.c.hidden_by_participant_ids.op("@>")(
            cast([str(user_id.value)], JSONB)
        )

    def _counts_for_stats_filter(self, user_id: UserId):
        """
        Excluye las que el usuario ha dejado fuera de sus estadisticas.

        Es una marca DISTINTA de ocultar: estas si salen en el historial, solo
        que no cuentan (ver exclude_from_stats_for()).
        """
        return ~quick_matches_table.c.stats_excluded_by_participant_ids.op("@>")(
            cast([str(user_id.value)], JSONB)
        )

    @staticmethod
    def _played_at():
        """Cuando se jugo, como `QuickMatch.played_at`: al empezar, o al crearla."""
        return func.coalesce(QuickMatch._started_at, QuickMatch._created_at)

    async def list_for_user(
        self,
        user_id: UserId,
        status: QuickMatchStatus | None = None,
        limit: int = 20,
        offset: int = 0,
        golf_course_id: GolfCourseId | None = None,
    ) -> list[QuickMatch]:
        """Las del usuario (participa y no las oculto), la ultima jugada primero; con campo, solo ese."""
        conditions = self._user_list_conditions(user_id, status, golf_course_id)

        stmt = (
            select(QuickMatch)
            .where(and_(*conditions))
            # El id desempata: con la misma hora, el orden no cambia entre
            # llamadas ni repite o salta filas al paginar (`/code-review`)
            .order_by(self._played_at().desc(), QuickMatch._id.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_ids_for_user(
        self, user_id: UserId, status: QuickMatchStatus, limit: int
    ) -> list[QuickMatchId]:
        """Solo la columna `id`, con las condiciones de la lista."""
        stmt = (
            select(quick_matches_table.c.id)
            .where(and_(*self._user_list_conditions(user_id, status, None)))
            .order_by(quick_matches_table.c.id)
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    def _user_list_conditions(
        self,
        user_id: UserId,
        status: QuickMatchStatus | None,
        golf_course_id: GolfCourseId | None,
    ) -> list[ColumnElement[bool]]:
        """Las mismas para listar y contar: la pagina y su total no se separan."""
        conditions = [
            self._participant_filter(user_id),
            self._not_hidden_filter(user_id),
            # La que guardó el asistente sin empezar no sale hasta empezar (ADR-067, FE #848)
            not_(
                and_(
                    QuickMatch._status == QuickMatchStatus.PENDING,
                    QuickMatch._from_wizard.is_(True),
                )
            ),
        ]
        if status is not None:
            conditions.append(QuickMatch._status == status)
        if golf_course_id is not None:
            conditions.append(QuickMatch._golf_course_id == golf_course_id)
        return conditions

    async def list_for_stats(
        self,
        user_id: UserId,
        status: QuickMatchStatus | None = None,
        limit: int | None = None,
    ) -> list[QuickMatch]:
        """
        Partidas que SI cuentan en las estadisticas del usuario.

        Metodo propio y no un parametro de `list_for_user` a proposito: las dos
        consultas responden a preguntas distintas —«que enseno en su historial»
        frente a «que entra en sus numeros»— y separarlas evita el fallo que
        tuvo esto antes de existir la marca nueva, cuando las estadisticas se
        apoyaban en el filtro del historial y bastaba con relajarlo para que
        empezaran a contar partidas que el usuario habia excluido, en silencio.

        `limit` sin valor trae el historial entero: quien calcula decide
        cuantas vueltas agrega, y un tope por defecto aqui recortaria la media
        de alguien sin que nada lo dijera.

        Descarta LAS DOS marcas a proposito, y eso significa que la papelera
        sigue sacando de las estadisticas ademas de sacar de la lista. La
        separacion de BE #242 es de una sola direccion: el ojo no oculta, pero
        ocultar si deja de contar. Es defendible —una partida que has quitado de
        tu historial no deberia seguir moviendo tu media—, pero es una decision,
        no un descuido, y el aviso de la papelera en la aplicacion lo dice con
        todas las letras antes de confirmar.
        """
        conditions = [
            self._participant_filter(user_id),
            self._not_hidden_filter(user_id),
            self._counts_for_stats_filter(user_id),
        ]
        if status is not None:
            conditions.append(QuickMatch._status == status)

        stmt = select(QuickMatch).where(and_(*conditions)).order_by(self._played_at().desc())
        if limit is not None:
            stmt = stmt.limit(limit)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def count_for_user(
        self,
        user_id: UserId,
        status: QuickMatchStatus | None = None,
        golf_course_id: GolfCourseId | None = None,
    ) -> int:
        """El total de `list_for_user` con los mismos filtros, sin paginar."""
        conditions = self._user_list_conditions(user_id, status, golf_course_id)

        stmt = select(func.count()).select_from(QuickMatch).where(and_(*conditions))
        result = await self._session.execute(stmt)
        return result.scalar() or 0

    async def count_all(self) -> int:
        """Cuenta el total de partidas rapidas en el sistema."""
        stmt = select(func.count()).select_from(QuickMatch)
        result = await self._session.execute(stmt)
        return result.scalar() or 0

    async def find_unfinished_with_user(self, user_id: UserId) -> list[QuickMatch]:
        acabadas = [s for s in QuickMatchStatus if s.is_final()]
        stmt = select(QuickMatch).where(
            QuickMatch._status.not_in(acabadas),
            or_(QuickMatch._creator_id == user_id, self._participant_filter(user_id)),
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_shared_by(
        self, user_id: UserId, other_id: UserId, status: QuickMatchStatus
    ) -> list[QuickMatch]:
        conditions = [
            self._participant_filter(user_id),
            self._participant_filter(other_id),
            self._not_hidden_filter(user_id),
            self._not_hidden_filter(other_id),
            QuickMatch._status == status,
        ]
        stmt = select(QuickMatch).where(and_(*conditions)).order_by(self._played_at().desc())
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_completed_for_users(self, user_ids: list[UserId]) -> list[QuickMatch]:
        if not user_ids:
            return []
        stmt = select(QuickMatch).where(
            QuickMatch._status == QuickMatchStatus.COMPLETED,
            or_(*[self._participant_filter(user_id) for user_id in set(user_ids)]),
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def find_trashed_with_participant(self, user_id: UserId) -> list[QuickMatchId]:
        stmt = (
            select(quick_matches_table.c.id)
            .where(
                self._participant_filter(user_id),
                func.jsonb_array_length(quick_matches_table.c.hidden_by_participant_ids) > 0,
            )
            .order_by(quick_matches_table.c.id)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_open(self) -> list[QuickMatch]:
        stmt = (
            select(QuickMatch)
            .where(QuickMatch._status.in_([QuickMatchStatus.PENDING, QuickMatchStatus.IN_PROGRESS]))
            .order_by(QuickMatch._created_at)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())
