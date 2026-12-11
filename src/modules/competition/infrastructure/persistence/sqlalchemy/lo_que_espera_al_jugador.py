"""
Las lecturas del número del icono en Postgres (ADR-063): una consulta por método, sin
cargar competiciones ni bucles por competición.

Cada consulta reproduce una regla del dominio. Los tests de integración
(`test_lo_que_espera_al_jugador_en_postgres.py`) comparan cada una con el caso de uso que
ya aplica esa regla, para que no se separen.
"""

import uuid
from collections.abc import Sequence
from datetime import date, datetime

from sqlalchemy import and_, cast, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.competition.application.ports.lo_que_espera_al_jugador_port import (
    ILoQueEsperaAlJugador,
    PartidaAbierta,
    PistasDeLoPendiente,
)
from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.value_objects.competition_status import (
    SE_JUEGA,
    CompetitionStatus,
)
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.competition.domain.value_objects.estado_de_tarjeta import EstadoDeTarjeta
from src.modules.competition.domain.value_objects.estado_partida import EstadoPartida
from src.modules.competition.domain.value_objects.match_id import MatchId
from src.modules.competition.domain.value_objects.match_status import MatchStatus
from src.modules.competition.domain.value_objects.partida_id import PartidaId
from src.modules.competition.domain.value_objects.round_status import RoundStatus
from src.modules.competition.domain.value_objects.setup_mode import SetupMode
from src.modules.competition.infrastructure.persistence.sqlalchemy.invitation_repository import (
    suya_y_aceptable,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.mappers import (
    competitions_table,
    enrollments_table,
    handicap_updates_table,
    hole_scores_table,
    invitations_table,
    matches_table,
    rounds_table,
    tee_group_hole_scores_table,
    tee_group_players_table,
    tee_groups_table,
    tee_window_places_table,
)
from src.modules.user.domain.value_objects.user_id import UserId

_EN_JUEGO = [estado.value for estado in SE_JUEGA]

# Como `MatchGenerationBlockJsonType.process_result_value`: sin motivo es NULL, el
# `null` de JSON o un objeto vacío
_CON_MOTIVO_SIN_PARTIDOS = text(
    "rounds.match_generation_block IS NOT NULL"
    " AND rounds.match_generation_block NOT IN ('null'::jsonb, '{}'::jsonb)"
)


def _valor(identificador: object) -> object:
    """El valor de un id: su Value Object (las columnas con tipo propio) o tal cual."""
    return getattr(identificador, "value", identificador)


class SQLAlchemyLoQueEsperaAlJugador(ILoQueEsperaAlJugador):
    """Sobre la sesión de la petición: solo lee."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def invitaciones_por_contestar(
        self, user_id: UserId, email_verificado: str | None, ahora: datetime
    ) -> list[str]:
        # La misma condición que `pendiente_de` y `find_acceptable_ids`: PENDING y sin
        # caducar, por su cuenta o por su correo (una fila por invitación)
        consulta = select(invitations_table.c.id).where(
            suya_y_aceptable(user_id, email_verificado, ahora)
        )
        return [str(i.value) for i in (await self._session.execute(consulta)).scalars().all()]

    async def solicitudes_por_aprobar(self, user_id: UserId) -> list[tuple[str, str]]:
        # Las REQUESTED de sus competiciones ACTIVE; quien cuenta, una por competición
        # (decisión del dueño, 3 dic 2026)
        suyas = select(competitions_table.c.id).where(
            competitions_table.c.creator_id == user_id,
            competitions_table.c.status == CompetitionStatus.ACTIVE.value,
        )
        consulta = select(enrollments_table.c.competition_id, enrollments_table.c.user_id).where(
            enrollments_table.c.competition_id.in_(suyas),
            enrollments_table.c.status == EnrollmentStatus.REQUESTED.value,
        )
        filas = (await self._session.execute(consulta)).all()
        return [(str(_valor(c)), str(_valor(u))) for c, u in filas]

    async def sesiones_sin_partidos(self, user_id: UserId) -> int:
        # Como ListMySessionsWithoutMatchesUseCase: sus competiciones en juego, las
        # sesiones con motivo
        consulta = (
            select(func.count())
            .select_from(
                rounds_table.join(
                    competitions_table, competitions_table.c.id == rounds_table.c.competition_id
                )
            )
            .where(
                competitions_table.c.creator_id == user_id,
                competitions_table.c.status.in_(_EN_JUEGO),
                _CON_MOTIVO_SIN_PARTIDOS,
            )
        )
        return int(await self._session.scalar(consulta) or 0)

    async def pistas(self, user_id: UserId) -> PistasDeLoPendiente:
        c = competitions_table.c
        # Sobres: capitán de una Ryder por sobres sin cancelar ni acabar, con alguna
        # sesión esperando partidos (ListMyPendingEnvelopesUseCase decide el resto)
        sobres = exists().where(
            or_(c.team_a_captain_id == user_id, c.team_b_captain_id == user_id),
            c.setup_mode == SetupMode.RYDER_CUP,
            c.status.not_in([CompetitionStatus.CANCELLED.value, CompetitionStatus.COMPLETED.value]),
            exists().where(
                rounds_table.c.competition_id == c.id,
                rounds_table.c.status == RoundStatus.PENDING_MATCHES,
            ),
        )
        # Hándicaps: una competición CLOSED con alguna actualización, que organiza o en
        # la que está inscrito (ListMyHandicapsNotUpdatedUseCase decide el resto)
        handicaps = exists().where(
            c.status == CompetitionStatus.CLOSED.value,
            exists().where(handicap_updates_table.c.competition_id == c.id),
            or_(
                c.creator_id == user_id,
                exists().where(
                    enrollments_table.c.competition_id == c.id,
                    enrollments_table.c.user_id == user_id,
                    enrollments_table.c.status == EnrollmentStatus.APPROVED.value,
                ),
            ),
        )
        # Plazas: una asignada desde la lista de espera y sin ver (`asignadas_sin_ver`)
        plazas = exists().where(
            tee_window_places_table.c.user_id == user_id,
            tee_window_places_table.c.from_waiting_list_at.is_not(None),
            tee_window_places_table.c.acknowledged_at.is_(None),
        )
        fila = (await self._session.execute(select(sobres, handicaps, plazas))).one()
        return PistasDeLoPendiente(
            sobres=bool(fila[0]), handicaps=bool(fila[1]), plazas=bool(fila[2])
        )

    async def partidos_abiertos(self, user_id: UserId, desde: date, hasta: date) -> list[Match]:
        # Por contención, como `find_by_rounds_for_player`: los dos bandos son JSONB
        jugador = cast([{"user_id": str(user_id.value)}], JSONB)
        consulta = (
            select(Match)
            .join(rounds_table, rounds_table.c.id == matches_table.c.round_id)
            .join(competitions_table, competitions_table.c.id == rounds_table.c.competition_id)
            .where(
                or_(
                    matches_table.c.team_a_players.op("@>")(jugador),
                    matches_table.c.team_b_players.op("@>")(jugador),
                ),
                competitions_table.c.status.in_(_EN_JUEGO),
                or_(
                    matches_table.c.status == MatchStatus.IN_PROGRESS,
                    and_(
                        matches_table.c.status == MatchStatus.SCHEDULED,
                        rounds_table.c.round_date.between(desde, hasta),
                    ),
                ),
            )
        )
        return list((await self._session.execute(consulta)).scalars().all())

    async def hoyos_por_validar(self, match_ids: Sequence[MatchId]) -> set[tuple[MatchId, UserId]]:
        if not match_ids:
            return set()
        h = hole_scores_table.c
        consulta = (
            select(h.match_id, h.player_user_id)
            .where(
                h.match_id.in_(list(match_ids)),
                h.own_submitted.is_(True),
                h.marker_submitted.is_(False),
            )
            .distinct()
        )
        return {(fila[0], fila[1]) for fila in (await self._session.execute(consulta)).all()}

    async def partidas_abiertas(
        self, user_id: UserId, desde: date, hasta: date
    ) -> list[PartidaAbierta]:
        yo = tee_group_players_table.alias("yo")
        g = tee_groups_table.c
        golpes = tee_group_hole_scores_table.c
        # `Partida.may_mark`: marca a quien dice su `marks_user_id`. Un hoyo suyo apuntado
        # por él y sin validar por su marcador
        por_validar = exists().where(
            golpes.group_id == yo.c.group_id,
            golpes.user_id == yo.c.marks_user_id,
            golpes.own_submitted.is_(True),
            golpes.marker_submitted.is_(False),
        )
        consulta = (
            select(g.id, g.round_id, g.status, yo.c.card_status, por_validar.label("valida"))
            .select_from(
                yo.join(tee_groups_table, g.id == yo.c.group_id)
                .join(rounds_table, rounds_table.c.id == g.round_id)
                .join(competitions_table, competitions_table.c.id == g.competition_id)
            )
            .where(
                yo.c.user_id == user_id,
                competitions_table.c.status.in_(_EN_JUEGO),
                or_(
                    g.status == EstadoPartida.IN_PROGRESS.value,
                    and_(
                        g.status == EstadoPartida.SCHEDULED.value,
                        rounds_table.c.round_date.between(desde, hasta),
                    ),
                ),
            )
        )
        return [
            PartidaAbierta(
                partida_id=PartidaId(uuid.UUID(fila.id)),
                round_id=fila.round_id,
                estado=EstadoPartida(fila.status),
                mi_tarjeta=EstadoDeTarjeta(fila.card_status),
                hoyos_por_validar=bool(fila.valida),
            )
            for fila in (await self._session.execute(consulta)).all()
        ]
