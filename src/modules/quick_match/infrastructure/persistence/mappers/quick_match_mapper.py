"""
SQLAlchemy Mapper for QuickMatch aggregate (QuickMatch module).

Tablas:
- quick_matches (agregado raiz; participantes y scorer_ids como JSONB embebido)
- quick_match_hole_scores (scores por hoyo, modelo simple sin validacion dual)
"""

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy.types
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Table,
    inspect,
)
from sqlalchemy.dialects.postgresql import JSONB

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.entities.quick_match_hole_score import QuickMatchHoleScore
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_hole_score_id import (
    QuickMatchHoleScoreId,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    ClaimedSlot,
    QuickMatchParticipant,
    ReleasedClaim,
)
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.play_mode import PlayMode
from src.shared.domain.value_objects.scoring_format import ScoringFormat
from src.shared.infrastructure.persistence.sqlalchemy.base import mapper_registry, metadata
from src.shared.infrastructure.persistence.sqlalchemy.tipos_de_id import tipo_de_id

# ============================================================================
# TypeDecorators for Value Objects (MUST be before tables)
# ============================================================================


QuickMatchIdType = tipo_de_id(QuickMatchId, columna="uuid")
QuickMatchHoleScoreIdType = tipo_de_id(QuickMatchHoleScoreId, columna="uuid")
ParticipantIdType = tipo_de_id(ParticipantId, columna="uuid")
QuickMatchUserIdType = tipo_de_id(UserId)
QuickMatchGolfCourseIdType = tipo_de_id(GolfCourseId, columna="uuid")


class QuickMatchStatusType(sqlalchemy.types.TypeDecorator[QuickMatchStatus]):
    """TypeDecorator para QuickMatchStatus Value Object."""

    impl = String(20)
    cache_ok = True

    def process_bind_param(self, value: QuickMatchStatus | None, dialect: Any) -> str | None:
        if value is None:
            return None
        return value.value

    def process_result_value(self, value: str | None, dialect: Any) -> QuickMatchStatus | None:
        if value is None:
            return None
        return QuickMatchStatus(value)


class MatchFormatType(sqlalchemy.types.TypeDecorator[MatchFormat]):
    """
    TypeDecorator local para MatchFormat (VO compartido con `competition`).

    Se define localmente (en vez de importar el decorator de `competition`)
    para mantener el modulo `quick_match` desacoplado de la infraestructura
    de persistencia de `competition`.
    """

    impl = String(20)
    cache_ok = True

    def process_bind_param(self, value: MatchFormat | None, dialect: Any) -> str | None:
        if value is None:
            return None
        return value.value

    def process_result_value(self, value: str | None, dialect: Any) -> MatchFormat | None:
        if value is None:
            return None
        return MatchFormat(value)


class PlayModeType(sqlalchemy.types.TypeDecorator[PlayMode]):
    """
    TypeDecorator local para PlayMode (VO compartido con `competition`).

    Como MatchFormatType: se comparte el Value Object, no el decorator, para no
    acoplar la persistencia de los dos modulos.
    """

    impl = String(20)
    cache_ok = True

    def process_bind_param(self, value: PlayMode | None, dialect: Any) -> str | None:
        if value is None:
            return None
        return value.value

    def process_result_value(self, value: str | None, dialect: Any) -> PlayMode | None:
        if value is None:
            return None
        return PlayMode(value)


class ScoringFormatType(sqlalchemy.types.TypeDecorator[ScoringFormat]):
    """TypeDecorator para ScoringFormat (VO local a quick_match, formato de partido libre)."""

    impl = String(20)
    cache_ok = True

    def process_bind_param(self, value: ScoringFormat | None, dialect: Any) -> str | None:
        if value is None:
            return None
        return value.value

    def process_result_value(self, value: str | None, dialect: Any) -> ScoringFormat | None:
        if value is None:
            return None
        return ScoringFormat(value)


def _hueco_a_json(hueco: ClaimedSlot | None) -> dict[str, Any] | None:
    """El hueco reservado que ocupó, a JSONB (ADR-066)."""
    if hueco is None:
        return None
    return {
        "slot_id": str(hueco.slot_id.value),
        "first_name": hueco.first_name,
        "last_name": hueco.last_name,
        "handicap": hueco.handicap,
        "claimed_at": hueco.claimed_at.isoformat() if hueco.claimed_at else None,
        "released_before": hueco.released_before.isoformat() if hueco.released_before else None,
        "max_hole": hueco.max_hole,
        "covered_by": str(hueco.covered_by.value) if hueco.covered_by else None,
        # La barra que le puso el creador al hueco (ADR-067)
        "tee_color": hueco.tee_color.value if hueco.tee_color else None,
        "tee_gender": hueco.tee_gender.value if hueco.tee_gender else None,
    }


def _liberado_a_json(liberado: ReleasedClaim | None) -> dict[str, Any] | None:
    """Quién ocupaba el hueco liberado y cuándo, a JSONB (ADR-066)."""
    if liberado is None:
        return None
    return {
        "user_id": str(liberado.user_id.value),
        "released_at": liberado.released_at.isoformat(),
        "was_scorer": liberado.was_scorer,
        "claimed_at": liberado.claimed_at.isoformat() if liberado.claimed_at else None,
        "max_hole": liberado.max_hole,
    }


def _liberado_de_json(liberado: dict[str, Any] | None) -> ReleasedClaim | None:
    """JSONB a quién ocupaba el hueco liberado; ausente en los de antes."""
    if not liberado:
        return None
    return ReleasedClaim(
        user_id=UserId(liberado["user_id"]),
        released_at=datetime.fromisoformat(liberado["released_at"]),
        was_scorer=bool(liberado.get("was_scorer", False)),
        claimed_at=(
            datetime.fromisoformat(liberado["claimed_at"]) if liberado.get("claimed_at") else None
        ),
        max_hole=liberado.get("max_hole"),
    )


def _hueco_de_json(hueco: dict[str, Any] | None) -> ClaimedSlot | None:
    """JSONB al hueco reservado que ocupó; ausente en las de antes."""
    if not hueco:
        return None
    return ClaimedSlot(
        slot_id=ParticipantId(hueco["slot_id"]),
        first_name=hueco["first_name"],
        # Opcionales, como en el participante: un hueco basta con el nombre
        last_name=hueco.get("last_name"),
        handicap=hueco.get("handicap"),
        # Los ocupados antes de guardarlo no lo tienen
        claimed_at=datetime.fromisoformat(hueco["claimed_at"]) if hueco.get("claimed_at") else None,
        released_before=(
            datetime.fromisoformat(hueco["released_before"])
            if hueco.get("released_before")
            else None
        ),
        max_hole=hueco.get("max_hole"),
        covered_by=ParticipantId(hueco["covered_by"]) if hueco.get("covered_by") else None,
        tee_color=TeeColor(hueco["tee_color"]) if hueco.get("tee_color") else None,
        tee_gender=Gender(hueco["tee_gender"]) if hueco.get("tee_gender") else None,
    )


class QuickMatchParticipantsJsonType(sqlalchemy.types.TypeDecorator[list]):
    """
    TypeDecorator para serializar list[QuickMatchParticipant] a/desde JSONB.

    Cada QuickMatchParticipant se serializa como:
    {
        "participant_id": "uuid-string",
        "user_id": "uuid-string" | null,       # null para invitados
        "first_name": "..." | null,             # solo invitados
        "last_name": "..." | null,              # solo invitados
        "handicap": number | null,              # solo invitados (opcional)
        "custom_handicap": number | null,       # solo registrados (override, opcional)
        "team": "A" | "B" | null,
        "tee_color": "YELLOW" | ... | null,
        "tee_gender": "MALE" | "FEMALE" | null,
        "starting_handicap": number | null,     # índice fijado al empezar (BE #514)
        "handicap_frozen": bool,                # ausente en partidas de antes = sin fijar
        "joined_via_link_id": "uuid" | null,    # entró por el enlace (ADR-066); ausente = no
        "reserved_for_link": bool,              # hueco reservado para el enlace (ADR-066)
        "prepared": bool,                       # sitio de WhatsApp sin confirmar (ADR-067)
        "claimed_slot": {"slot_id", "first_name", "last_name", "handicap", "claimed_at",
                         "released_before", "max_hole", "covered_by", "tee_color",
                         "tee_gender"} | null
        "released_claim": {"user_id", "released_at", "was_scorer", "claimed_at", "max_hole"}
                          | null
        "freed_after_claim": bool,              # libre otra vez tras ocuparlo (ADR-067);
                                                # ausente en los de antes = no
                                                # el hueco que ocupó con su cuenta (ADR-066)
    }
    """

    impl = JSONB
    cache_ok = True

    def process_bind_param(self, value: list | None, dialect: Any) -> list | None:
        """Participantes a JSONB, con el índice fijado al empezar."""
        if value is None:
            return None
        return [
            {
                "participant_id": str(p.participant_id.value),
                "user_id": str(p.user_id.value) if p.user_id else None,
                "first_name": p.first_name,
                "last_name": p.last_name,
                "handicap": p.handicap,
                "custom_handicap": p.custom_handicap,
                "team": p.team,
                "tee_color": p.tee_color.value if p.tee_color else None,
                "tee_gender": p.tee_gender.value if p.tee_gender else None,
                "starting_handicap": p.starting_handicap,
                "handicap_frozen": p.handicap_frozen,
                "joined_via_link_id": (str(p.joined_via_link_id) if p.joined_via_link_id else None),
                "reserved_for_link": p.reserved_for_link,
                "prepared": p.prepared,
                "claimed_slot": _hueco_a_json(p.claimed_slot),
                "released_claim": _liberado_a_json(p.released_claim),
                "freed_after_claim": p.freed_after_claim,
            }
            for p in value
        ]

    def process_result_value(self, value: list | None, dialect: Any) -> list | None:
        """JSONB a participantes; sin las claves del fijado, la partida es de antes y no está fijada."""
        if value is None:
            return None
        participants = []
        for p in value:
            participants.append(
                QuickMatchParticipant(
                    participant_id=ParticipantId(p["participant_id"]),
                    user_id=UserId(uuid.UUID(p["user_id"])) if p.get("user_id") else None,
                    first_name=p.get("first_name"),
                    last_name=p.get("last_name"),
                    handicap=p.get("handicap"),
                    custom_handicap=p.get("custom_handicap"),
                    team=p.get("team"),
                    tee_color=(TeeColor(p["tee_color"]) if p.get("tee_color") else None),
                    tee_gender=Gender(p["tee_gender"]) if p.get("tee_gender") else None,
                    starting_handicap=p.get("starting_handicap"),
                    handicap_frozen=bool(p.get("handicap_frozen", False)),
                    joined_via_link_id=(
                        uuid.UUID(p["joined_via_link_id"]) if p.get("joined_via_link_id") else None
                    ),
                    reserved_for_link=bool(p.get("reserved_for_link", False)),
                    prepared=bool(p.get("prepared", False)),
                    claimed_slot=_hueco_de_json(p.get("claimed_slot")),
                    released_claim=_liberado_de_json(p.get("released_claim")),
                    freed_after_claim=bool(p.get("freed_after_claim", False)),
                )
            )
        return participants


class ScorerIdsJsonType(sqlalchemy.types.TypeDecorator[list]):
    """
    TypeDecorator para serializar list[ParticipantId] a/desde JSONB.

    Generico: se reutiliza para `scorer_ids`, `hidden_by_participant_ids` y
    `stats_excluded_by_participant_ids` (misma forma, listas de ParticipantId).
    """

    impl = JSONB
    cache_ok = True

    def process_bind_param(self, value: list | None, dialect: Any) -> list | None:
        if value is None:
            return None
        return [str(pid.value) for pid in value]

    def process_result_value(self, value: list | None, dialect: Any) -> list | None:
        if value is None:
            return []
        return [ParticipantId(v) for v in value]


# ============================================================================
# TABLA QUICK_MATCHES
# ============================================================================

quick_matches_table = Table(
    "quick_matches",
    metadata,
    Column("id", QuickMatchIdType, primary_key=True),
    Column(
        "creator_id",
        QuickMatchUserIdType,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "golf_course_id",
        QuickMatchGolfCourseIdType,
        ForeignKey("golf_courses.id"),
        nullable=False,
    ),
    Column("match_format", MatchFormatType, nullable=True),
    Column("scoring_format", ScoringFormatType, nullable=True),
    Column("status", QuickMatchStatusType, nullable=False),
    Column("name", String(100), nullable=True),
    Column("allowance_percentage", Integer, nullable=True),
    Column("play_mode", PlayModeType, nullable=False, default=PlayMode.HANDICAP),
    Column("participants", QuickMatchParticipantsJsonType, nullable=False),
    Column("scorer_ids", ScorerIdsJsonType, nullable=False, default=list),
    Column("hidden_by_participant_ids", ScorerIdsJsonType, nullable=False, default=list),
    # Quien deja la partida fuera de SUS estadisticas sin sacarla del historial:
    # la sigue viendo, marcada, y puede volver atras. Antes esto y ocultarla
    # eran la misma marca y el mismo boton (BE #242).
    Column("stats_excluded_by_participant_ids", ScorerIdsJsonType, nullable=False, default=list),
    # A quienes quitó el creador: el enlace de invitación no les deja volver (ADR-066)
    Column("removed_by_creator_ids", ScorerIdsJsonType, nullable=False, default=list),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
    # Cuándo empezó, para cerrarla sola al acabar el día siguiente; las de
    # antes de guardarlo, NULL (cuentan desde `created_at`)
    Column("started_at", DateTime, nullable=True),
    # El último fin (la ventana de 7 días para reabrirla) y la última reapertura (el
    # plazo del cierre automático), API #146. NULL: sin terminar, o de antes
    Column("finished_at", DateTime, nullable=True),
    Column("reopened_at", DateTime, nullable=True),
    # Cuántas veces se reabrió: como mucho 3 (API #146)
    Column("reopen_count", Integer, nullable=False, server_default="0", default=0),
    # La guardó el asistente sin empezar para invitar por WhatsApp (ADR-067; migración
    # e5b7d9f1a3c6): fuera de «Mis partidas» hasta empezar; abandonada, se borra a las 24 h
    Column("from_wizard", Boolean, nullable=False, server_default="false", default=False),
    CheckConstraint(
        "(match_format IS NULL) <> (scoring_format IS NULL)",
        name="ck_quick_matches_exactly_one_format",
    ),
)


# ============================================================================
# TABLA QUICK_MATCH_HOLE_SCORES
# ============================================================================

quick_match_hole_scores_table = Table(
    "quick_match_hole_scores",
    metadata,
    Column("id", QuickMatchHoleScoreIdType, primary_key=True),
    Column(
        "quick_match_id",
        QuickMatchIdType,
        ForeignKey("quick_matches.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("hole_number", Integer, nullable=False),
    # participant_id NO tiene FK a `users`: puede ser un invitado sin cuenta.
    Column("participant_id", ParticipantIdType, nullable=False),
    # Nulo es la raya: hoyo acabado sin numero porque el jugador recogio. No
    # tener fila es otra cosa —hoyo sin anotar—, y las dos se distinguen.
    Column("score", Integer, nullable=True),
    Column("recorded_by_participant_id", ParticipantIdType, nullable=False),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
)


def start_quick_match_mappers() -> None:
    """
    Inicia el mapeo entre entidades del modulo QuickMatch y tablas de BD.

    Es idempotente: puede llamarse multiples veces sin efectos adversos.
    """
    if inspect(QuickMatch, raiseerr=False) is None:
        mapper_registry.map_imperatively(
            QuickMatch,
            quick_matches_table,
            properties={
                "_id": quick_matches_table.c.id,
                "_creator_id": quick_matches_table.c.creator_id,
                "_golf_course_id": quick_matches_table.c.golf_course_id,
                "_match_format": quick_matches_table.c.match_format,
                "_scoring_format": quick_matches_table.c.scoring_format,
                "_status": quick_matches_table.c.status,
                "_name": quick_matches_table.c.name,
                "_allowance_percentage": quick_matches_table.c.allowance_percentage,
                "_play_mode": quick_matches_table.c.play_mode,
                "_participants": quick_matches_table.c.participants,
                "_scorer_ids": quick_matches_table.c.scorer_ids,
                "_hidden_by_participant_ids": quick_matches_table.c.hidden_by_participant_ids,
                "_removed_by_creator_ids": quick_matches_table.c.removed_by_creator_ids,
                "_stats_excluded_by_participant_ids": (
                    quick_matches_table.c.stats_excluded_by_participant_ids
                ),
                "_created_at": quick_matches_table.c.created_at,
                "_updated_at": quick_matches_table.c.updated_at,
                "_started_at": quick_matches_table.c.started_at,
                "_finished_at": quick_matches_table.c.finished_at,
                "_reopened_at": quick_matches_table.c.reopened_at,
                "_reopen_count": quick_matches_table.c.reopen_count,
                "_from_wizard": quick_matches_table.c.from_wizard,
            },
        )

    if inspect(QuickMatchHoleScore, raiseerr=False) is None:
        mapper_registry.map_imperatively(
            QuickMatchHoleScore,
            quick_match_hole_scores_table,
            properties={
                "_id": quick_match_hole_scores_table.c.id,
                "_quick_match_id": quick_match_hole_scores_table.c.quick_match_id,
                "_hole_number": quick_match_hole_scores_table.c.hole_number,
                "_participant_id": quick_match_hole_scores_table.c.participant_id,
                "_score": quick_match_hole_scores_table.c.score,
                "_recorded_by_participant_id": (
                    quick_match_hole_scores_table.c.recorded_by_participant_id
                ),
                "_created_at": quick_match_hole_scores_table.c.created_at,
                "_updated_at": quick_match_hole_scores_table.c.updated_at,
            },
        )
