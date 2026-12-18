"""
Cómo acabó una partida rápida terminada: la clasificación de Stableford o Medal y el
resultado del match play (BE-2, bloque D). Un solo cálculo para lo que se publica en
Actividad y para la imagen que se comparte por WhatsApp (ADR-069): quién cuenta, el puesto
de cada uno y el desempate por el índice con el que jugó, iguales en los dos sitios.

**El puesto no lo guarda nadie**: la clasificación de la partida rápida la pinta el cliente
(`StablefordCalculator.rankParticipants`). Aquí se cuenta igual: los mismos golpes repartidos
que el detalle de la partida y las mismas reglas por hoyo (`StrokePlayScoring`). Un empate a
puntos (o a netos en Medal) lo deshace el menor hándicap índice con el que jugó cada uno; solo
con el mismo exacto comparten puesto, y sin hándicap cuenta como 0 (tabla del 22 oct 2026, H).

**Cuándo cuenta** (tabla del 22 oct 2026, A, `counted_round`): la referencia es el máximo de
hoyos anotados; cuentan quienes tienen exactamente esos hoyos y al menos 9, y entre ellos se
reparten puestos. Uno solo que cuenta es como quien juega solo: sin puesto (D18, A5). En match
play, cuenta si se decidió antes de tiempo o si los dos bandos entregaron los mismos hoyos.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from src.modules.golf_course.domain.entities.golf_course import GolfCourse
from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.golf_course.domain.services.stroke_context import StrokeContextBuilder
from src.modules.quick_match.application.services.match_play_result import (
    MatchPlayReading,
    match_play_reading,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.services.stroke_allocation_service import (
    ParticipantStrokes,
    StrokeAllocationService,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.social.domain.services.counted_round import (
    counting_units,
    holes_by_side,
    match_play_counts,
)
from src.modules.social.domain.services.ranking import Puesto, rank
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.match_play_scoring import MatchPlayScoring
from src.shared.domain.services.stroke_play_scoring import (
    NET_DOUBLE_BOGEY_OVER_PAR,
    StrokePlayScoring,
)
from src.shared.domain.value_objects.scoring_format import ScoringFormat


@dataclass(frozen=True)
class Totales:
    """La vuelta de uno sobre lo anotado, como la cuenta la clasificacion de la partida."""

    participant: QuickMatchParticipant
    points: int
    gross: int
    net: int
    par_played: int
    holes_played: int
    # Si jugo todos los hoyos de su tarjeta
    complete: bool

    @property
    def to_par(self) -> int:
        return self.net - self.par_played


@dataclass(frozen=True)
class Lectura:
    """Lo que hace falta para calcular cómo acabó cada uno."""

    match: QuickMatch
    course: GolfCourse
    scores: dict[ParticipantId, dict[int, int | None]]
    users: dict[UserId, User]
    strokes: dict[ParticipantId, ParticipantStrokes]
    # El índice con el que jugó cada uno la partida: el que desempata (H)
    handicaps: dict[ParticipantId, Decimal | None]
    # El fin leído, como VALOR: la versión con la que se escribe (API #146)
    finished_at: datetime | None = None


@dataclass(frozen=True)
class Clasificacion:
    """
    Las vueltas con hoyos, las que cuentan y su puesto. `hay_puesto` es falso con uno solo
    que cuenta (o ninguno): entonces nadie tiene puesto.
    """

    es_medal: bool
    vueltas: list[Totales]
    cuentan: list[Totales]
    puestos: dict[ParticipantId, Puesto]
    hay_puesto: bool


@dataclass(frozen=True)
class MatchPlay:
    """Los dos bandos (en su orden), el resultado y si cuenta."""

    bando_a: list[ParticipantId]
    bando_b: list[ParticipantId]
    resultado: MatchPlayReading
    cuenta: bool


async def lectura_de(
    match: QuickMatch,
    quick_match_uow: QuickMatchUnitOfWorkInterface,
    golf_course_uow: GolfCourseUnitOfWorkInterface,
    user_uow: UserUnitOfWorkInterface,
    stroke_allocation: StrokeAllocationService,
) -> Lectura | None:
    """
    Lo que hace falta para calcular cómo acabó cada uno, de esa partida y sin abrir
    ninguna unidad de trabajo: quien llama decide la transacción (y el bloqueo).
    """
    course = await golf_course_uow.golf_courses.find_by_id(match.golf_course_id)
    if course is None:
        return None
    anotados = await quick_match_uow.quick_match_hole_scores.find_by_match(match.id)
    registrados = [p.user_id for p in match.participants if p.user_id is not None]
    users = {u.id: u for u in await user_uow.users.find_by_ids(registrados)}

    scores: dict[ParticipantId, dict[int, int | None]] = {}
    for anotado in anotados:
        scores.setdefault(anotado.participant_id, {})[anotado.hole_number] = anotado.score
    handicaps = _indices(match, users)
    return Lectura(
        match,
        course,
        scores,
        users,
        _golpes(match, course, handicaps, stroke_allocation),
        handicaps,
        finished_at=match.finished_at,
    )


def _indices(match: QuickMatch, users: dict[UserId, User]) -> dict[ParticipantId, Decimal | None]:
    """El índice con el que juega cada uno: el fijado al empezar, o el de siempre."""
    handicaps: dict[ParticipantId, Decimal | None] = {}
    for p in match.participants:
        user: User | None = users.get(p.user_id) if p.user_id else None
        indice = p.effective_handicap(user.handicap.value if user and user.handicap else None)
        handicaps[p.participant_id] = None if indice is None else Decimal(str(indice))
    return handicaps


def _golpes(
    match: QuickMatch,
    course: GolfCourse,
    handicaps: dict[ParticipantId, Decimal | None],
    stroke_allocation: StrokeAllocationService,
) -> dict[ParticipantId, ParticipantStrokes]:
    """El reparto de golpes de la partida, el mismo que da su detalle."""
    contexto = StrokeContextBuilder.build(course)
    return stroke_allocation.allocate(
        participants=match.participants,
        handicaps=handicaps,
        tee_ratings=contexto.tee_ratings,
        holes_by_stroke_index=contexto.holes_by_stroke_index,
        holes_by_stroke_index_by_tee=contexto.holes_by_tee,
        match_format=match.match_format,
        allowance_percentage=match.get_effective_allowance(),
        play_mode=match.play_mode,
    )


def totales(lectura: Lectura, p: QuickMatchParticipant) -> Totales | None:
    """
    Puntos, bruto y neto de su vuelta, como `computeParticipantTotals` del cliente: contra la
    tarjeta de su barra, y la raya (recogio) a doble bogey neto, que no puntua.
    """
    anotados = lectura.scores.get(p.participant_id)
    if not anotados:
        return None
    golpes = lectura.strokes.get(p.participant_id)
    puntos = bruto = neto = par = hoyos = 0
    tarjeta = lectura.course.hole_card_for(p.tee_color, p.tee_gender)
    for hoyo in tarjeta:
        if hoyo.number not in anotados:
            continue
        recibe = golpes.strokes_on_hole(hoyo.number) if golpes else 0
        score = anotados[hoyo.number]
        hoyos += 1
        par += hoyo.par
        if score is None:
            # La raya: su doble bogey neto, `par + 2 + golpes recibidos`, de bruto, y
            # `par + 2` de neto (Agustin, 23 oct 2026)
            bruto += StrokePlayScoring.net_double_bogey(hoyo.par, recibe)
            neto += hoyo.par + NET_DOUBLE_BOGEY_OVER_PAR
            continue
        puntos += StrokePlayScoring.hole_points(score, hoyo.par, recibe)
        bruto += score
        neto += score - recibe
    if hoyos == 0:
        return None
    return Totales(p, puntos, bruto, neto, par, hoyos, complete=hoyos == len(tarjeta))


def clasificacion(lectura: Lectura) -> Clasificacion:
    """La clasificación de un Stableford o un Medal: quién cuenta y el puesto de cada uno."""
    match = lectura.match
    es_medal = match.scoring_format == ScoringFormat.MEDAL
    # Solo quien anoto algo: sin hoyos no hay vuelta que clasificar
    vueltas = [t for p in match.participants if (t := totales(lectura, p)) is not None]
    # Cuentan los que tienen los hoyos de la referencia, 9 o mas (tabla del 22 oct, A)
    cuentan_ids = counting_units(
        {pid: hoyos.keys() for pid, hoyos in lectura.scores.items() if hoyos}
    )
    cuentan = [v for v in vueltas if v.participant.participant_id in cuentan_ids]
    valores = [v.to_par if es_medal else v.points for v in cuentan]
    indices = [lectura.handicaps.get(v.participant.participant_id) for v in cuentan]
    puestos = dict(
        zip(
            (v.participant.participant_id for v in cuentan),
            rank(valores, indices, higher_is_better=not es_medal),
            strict=True,
        )
    )
    return Clasificacion(es_medal, vueltas, cuentan, puestos, hay_puesto=len(cuentan) > 1)


def match_play(lectura: Lectura, reglas: MatchPlayScoring) -> MatchPlay | None:
    """
    El resultado de un match play, el mismo que el historial de partidas y el cara a cara.
    None sin bandos o sin un solo hoyo de nadie.
    """
    match = lectura.match
    bandos = match.team_rosters()
    if bandos is None:
        return None
    bando_a, bando_b = bandos
    if not any(lectura.scores.get(p) for p in (*bando_a, *bando_b)):
        return None
    resultado = match_play_reading(match, lectura.scores, lectura.strokes, reglas)
    hoyos_a = holes_by_side(lectura.scores, bando_a, match.match_format)
    hoyos_b = holes_by_side(lectura.scores, bando_b, match.match_format)
    # Cuenta si se decidio antes de tiempo o si los dos bandos entregaron los mismos
    # hoyos, 9 o mas (tabla del 22 oct, A). Si no, sin terminar y sin tanteo
    cuenta = resultado.winner is not None and match_play_counts(
        hoyos_a, hoyos_b, resultado.decided_early
    )
    # Cada bando en el orden de la partida (los conjuntos no lo tienen)
    orden = [p.participant_id for p in match.participants]
    return MatchPlay(
        [p for p in orden if p in bando_a], [p for p in orden if p in bando_b], resultado, cuenta
    )
