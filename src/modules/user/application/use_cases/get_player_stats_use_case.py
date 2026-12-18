"""Caso de Uso: resumen de rendimiento de un jugador (BE #128, BE #167)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date as date_type
from decimal import Decimal

from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.golpe_de_partida import GolpeDePartida
from src.modules.competition.domain.entities.hole_score import HoleScore
from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.entities.partida import Partida
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.competition.domain.value_objects.estado_de_tarjeta import EstadoDeTarjeta
from src.modules.competition.domain.value_objects.match_id import MatchId
from src.modules.competition.domain.value_objects.match_player import MatchPlayer
from src.modules.competition.domain.value_objects.partida_id import PartidaId
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.golf_course.domain.entities.golf_course import GolfCourse
from src.modules.golf_course.domain.entities.hole import Hole
from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.golf_course.domain.services.stroke_context import StrokeContextBuilder
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.services.course_context import own_playing_handicap
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.entities.quick_match_hole_score import QuickMatchHoleScore
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.user.application.dto.player_stats_dto import (
    PlayerStatsResponseDTO,
    RoundDifferentialDTO,
    ScoringBreakdownResponseDTO,
)
from src.modules.user.application.services.tournament_round import (
    TournamentPlayer,
    is_scratch,
    tournament_index,
    tournament_personal_handicap,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.services.scoring_breakdown_calculator import (
    RoundOutcome,
    ScoringBreakdownCalculator,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.countable_round import HALF_ROUND_HOLES, countable_holes
from src.shared.domain.services.playing_handicap_calculator import TeeRating
from src.shared.domain.services.score_differential_calculator import (
    PlayedRound,
    ScoreDifferentialCalculator,
)
from src.shared.domain.services.stroke_play_scoring import (
    HoleSetup,
    StrokePlayScoring,
)
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.hole_outcome import HoleOutcome
from src.shared.domain.value_objects.match_format import MatchFormat

# Tope de partidas que se agregan para la media, por cada fuente. Sin él, una
# cuenta con años de historial cargaría todos sus scores para calcular un único
# número. Las consultas no crecen con él: todo se lee por lotes (M).
MAX_ROUNDS_AGGREGATED = 100

# El Score Differential se calcula con el Course Handicap, que es el Playing
# Handicap sin recortar por formato: el allowance reparte ventaja dentro de una
# partida, y el WHS mide la vuelta contra el campo, no contra los rivales.
COURSE_HANDICAP_ALLOWANCE = 100


# Una vuelta entera, para la mejor vuelta
_ROUND_HOLES = 2 * HALF_ROUND_HOLES


@dataclass(frozen=True)
class _ComputableRound:
    """
    Una vuelta entera ya reducida a lo que las estadísticas necesitan.

    `played_round` va en None cuando la vuelta no se puede convertir en un
    diferencial (no se sabe desde qué tee se jugó, o sus ratings no son válidos
    para el WHS). Esa vuelta sigue contando para la media y para el total: lo
    único que no puede hacer es decir a qué hándicap se jugó.
    """

    played_on: date_type
    to_par: int
    played_round: PlayedRound | None
    # Los hoyos de la vuelta, para el desglose de golpes (BE #168). La media de
    # arriba se suma de estos mismos, así que las dos vistas no pueden discrepar.
    holes: list[HoleOutcome] = field(default_factory=list)
    golf_course_id: str | None = None
    golf_course_name: str | None = None
    # De donde sale: la partida rapida, el partido de la Ryder o el grupo de
    # stroke play, y su torneo (23 oct 2026, el record del feed)
    source_id: str | None = None
    competition_id: str | None = None


@dataclass(frozen=True)
class _ValidatedHole:
    """
    Un hoyo validado de un grupo de stroke play, con la forma de la tarjeta de
    un partido (`HoleScore`): asi la vuelta se mide con el mismo recorrido.
    `own_score` nulo es una raya validada.
    """

    hole_number: int
    own_score: int | None
    own_submitted: bool = True


@dataclass(frozen=True)
class _GroupPlayer:
    """El jugador en su grupo, con la forma del jugador de un partido (`MatchPlayer`)."""

    player_handicap: Decimal
    tee_color: TeeColor
    tee_gender: Gender | None


class GetPlayerStatsUseCase:
    """
    Agrega el rendimiento de un jugador a partir de los módulos que lo generan.

    Solo cuentan las **vueltas terminadas y sin huecos** de partidas cerradas:
    vale la vuelta entera y valen los nueve de ida o los de vuelta, pero una
    tarjeta a la que le faltan hoyos sueltos queda fuera, tanto de la media como
    del contador de rondas. Media docena de vueltas comparables valen más que
    veinte a medio anotar, y un `rounds_played` que incluyera rondas que no
    entran en la media daría dos números que no cuadran entre sí.

    Media vuelta se lleva a la escala de 18 antes de mezclarla con el resto: sin
    eso, jugar nueve hoyos parecería mejorar el juego.

    Sobre esas mismas vueltas se calculan los **Score Differentials** del WHS
    (BE #167), que dicen a qué hándicap se jugó cada una. Ahí la exigencia es
    mayor: hace falta saber desde qué tee se jugó, porque sin Slope ni Course
    Rating no hay diferencial que calcular.

    Sigue el patrón de `GetAdminStatsUseCase`: los casos de uso de `user`
    reciben las unidades de trabajo de los módulos que consultan, en lugar de
    crear un módulo de lectura aparte.

    Se calcula al vuelo, sin precomputar: el historial de un jugador son unas
    pocas partidas, cambian con cada score anotado, y una estrategia de
    invalidación costaría más que la consulta que ahorra.
    """

    def __init__(
        self,
        user_uow: UserUnitOfWorkInterface,
        competition_uow: CompetitionUnitOfWorkInterface,
        quick_match_uow: QuickMatchUnitOfWorkInterface,
        golf_course_uow: GolfCourseUnitOfWorkInterface,
        stroke_play_scoring: StrokePlayScoring | None = None,
        differential_calculator: ScoreDifferentialCalculator | None = None,
    ):
        self._user_uow = user_uow
        self._competition_uow = competition_uow
        self._quick_match_uow = quick_match_uow
        self._golf_course_uow = golf_course_uow
        self._calculator = stroke_play_scoring or StrokePlayScoring()
        self._differentials = differential_calculator or ScoreDifferentialCalculator()
        self._breakdown = ScoringBreakdownCalculator()

    async def execute_breakdown(
        self, user_id: UserId, golf_course_id: GolfCourseId | None = None
    ) -> ScoringBreakdownResponseDTO:
        """
        Desglose de golpes del jugador (BE #168): dónde gana y dónde pierde.

        Mide sobre EXACTAMENTE las mismas vueltas que `execute`, porque sale de
        la misma recolección: si una tarjeta no entra en la media tampoco entra
        aquí, y al revés. Dos recorridos distintos acabarían dando dos verdades.

        Una cuenta sin vueltas devuelve el desglose vacío, no un 404: el panel
        de un usuario nuevo es un caso normal.
        """
        rounds = await self._collect_rounds(
            user_id, golf_course_id, await self._profile_handicap(user_id)
        )
        return self._desglose(rounds)

    async def execute_with_breakdown(
        self, user_id: UserId
    ) -> tuple[PlayerStatsResponseDTO, ScoringBreakdownResponseDTO]:
        """
        El resumen y el desglose de una sola recolección de vueltas (compartir las
        estadísticas, ADR-069): las mismas cifras que por separado, la mitad de lecturas.
        """
        handicap = await self._profile_handicap(user_id)
        rounds = await self._collect_rounds(user_id, None, handicap)
        return await self._resumen(user_id, None, handicap, rounds), self._desglose(rounds)

    def _desglose(self, rounds: list[_ComputableRound]) -> ScoringBreakdownResponseDTO:
        """El desglose de golpes de esas vueltas."""
        breakdown = self._breakdown.compute(
            [
                RoundOutcome(
                    golf_course_id=item.golf_course_id,
                    golf_course_name=item.golf_course_name,
                    holes=item.holes,
                )
                for item in rounds
            ]
        )

        return ScoringBreakdownResponseDTO.model_validate(breakdown)

    async def _profile_handicap(self, user_id: UserId) -> float | None:
        """El hándicap del perfil, o None si el jugador no tiene."""
        async with self._user_uow:
            user = await self._user_uow.users.find_by_id(user_id)
            return float(user.handicap.value) if user and user.handicap else None

    async def _tournament_counters(
        self, user_id: UserId, golf_course_id: GolfCourseId | None
    ) -> tuple[int, int]:
        """
        Torneos totales y activos del jugador: solo en los que está dentro (inscripción
        APPROVED). Una solicitud (su tarjeta reducida), una invitación sin aceptar o una
        inscripción cancelada, rechazada o retirada no cuentan (2.ª pasada del Kind, 12 dic
        2026). Activos, de esos, los torneos que aún no han terminado: ni COMPLETED ni
        CANCELLED (`is_final`; decisión del dueño, 12 dic 2026).

        Con un campo elegido van a cero: son globales del jugador y repetirlos
        dentro de un desglose por campo daría a entender que jugó ahí esos
        torneos.
        """
        if golf_course_id is not None:
            return 0, 0

        async with self._competition_uow:
            enrollments = await self._competition_uow.enrollments.find_by_user(user_id)
            dentro = [
                e.competition_id for e in enrollments if e.status is EnrollmentStatus.APPROVED
            ]
            # Una lectura ligera para todas: solo id y estado
            estados = await self._competition_uow.competitions.statuses_of(dentro)

        # Un torneo borrado ya no cuenta en ninguna de las dos
        activos = sum(1 for estado in estados.values() if not estado.is_final())
        return len(estados), activos

    async def _collect_rounds(
        self,
        user_id: UserId,
        golf_course_id: GolfCourseId | None,
        handicap: float | None,
    ) -> list["_ComputableRound"]:
        """
        Las vueltas computables del jugador, de las fuentes y ya ordenadas.

        La usan el resumen Y el desglose, y esa es la razón de que exista: si
        cada uno recolectara por su cuenta, bastaría con tocar una de las dos
        copias para que la media y el desglose dejaran de hablar de las mismas
        vueltas, sin que ningún test lo viera.
        """
        quick_rounds = await self._collect_quick_match_rounds(user_id, golf_course_id, handicap)

        async with self._competition_uow:
            competition_matches = await self._competition_uow.matches.find_completed_for_player(
                user_id, limit=MAX_ROUNDS_AGGREGATED
            )
            rounds_by_match = await self._rounds_by_match(competition_matches)
            scratch_competitions = await self._scratch_competitions(rounds_by_match)
            if golf_course_id is not None:
                competition_matches = [
                    match
                    for match in competition_matches
                    if self._match_course(match, rounds_by_match) == golf_course_id
                ]
            scorecards = await self._scorecards(competition_matches, user_id)

        competition_rounds = await self._collect_competition_rounds(
            user_id,
            competition_matches,
            rounds_by_match,
            scorecards,
            handicap,
            scratch_competitions,
        )

        stroke_play_rounds = await self._collect_stroke_play_rounds(
            user_id, golf_course_id, handicap
        )

        # Las fuentes llegan ordenadas por su cuenta; el registro del WHS es
        # cronológico y no distingue de dónde salió cada vuelta
        return sorted(
            quick_rounds + competition_rounds + stroke_play_rounds,
            key=lambda item: item.played_on,
            reverse=True,
        )

    async def execute(
        self,
        user_id: UserId,
        golf_course_id: GolfCourseId | None = None,
    ) -> PlayerStatsResponseDTO:
        """
        Resumen del jugador, opcionalmente restringido a un campo.

        Con `golf_course_id` solo entran las rondas de ese campo, y los
        contadores de torneos se dejan a cero: son globales del jugador y
        repetirlos en un desglose por campo induciría a error.
        """
        handicap = await self._profile_handicap(user_id)
        computable_rounds = await self._collect_rounds(user_id, golf_course_id, handicap)
        return await self._resumen(user_id, golf_course_id, handicap, computable_rounds)

    async def _resumen(
        self,
        user_id: UserId,
        golf_course_id: GolfCourseId | None,
        handicap: float | None,
        computable_rounds: list[_ComputableRound],
    ) -> PlayerStatsResponseDTO:
        """El resumen de esas vueltas, con los contadores de torneos del jugador."""
        tournaments_total, tournaments_active = await self._tournament_counters(
            user_id, golf_course_id
        )

        differentials = self._differentials.differentials(
            [item.played_round for item in computable_rounds if item.played_round is not None]
        )

        return PlayerStatsResponseDTO(
            handicap=handicap,
            handicap_trend=self._as_float(self._differentials.trend(differentials)),
            scoring_avg=self._average_to_par([item.to_par for item in computable_rounds]),
            rounds_played=len(computable_rounds),
            best_round=self._best_round(computable_rounds),
            tournaments_total=tournaments_total,
            tournaments_active=tournaments_active,
            estimated_index=self._as_float(self._differentials.estimated_index(differentials)),
            playing_avg=self._as_float(self._differentials.playing_average(differentials)),
            best_differential=self._as_float(self._differentials.best_differential(differentials)),
            rounds_with_differential=len(differentials),
            # La serie que se publica es la misma ventana que miran el índice y
            # la mejor vuelta: publicar más dejaría que un cliente calculase su
            # propio mínimo sobre vueltas que ninguna otra cifra está contando
            differentials=[
                float(value) for value in self._differentials.scoring_record(differentials)
            ],
        )

    @staticmethod
    def _best_round(rounds: list[_ComputableRound]) -> int | None:
        """
        Los golpes brutos de la mejor vuelta de 18 hoyos (ADR-069): de las mismas que
        cuentan para la media, solo las enteras, con la raya como doble bogey neto.
        """
        enteras = [sum(h.gross for h in r.holes) for r in rounds if len(r.holes) == _ROUND_HOLES]
        return min(enteras, default=None)

    async def execute_round_differentials(self, user_id: UserId) -> list[RoundDifferentialDTO]:
        """
        El diferencial de cada vuelta, con su día y su origen, de la más
        reciente a la más antigua: las mismas vueltas que el resumen. Con esto
        el récord del feed se mide solo contra las de días anteriores
        (decisión del 23 oct 2026). La API no lo usa.
        """
        handicap = await self._profile_handicap(user_id)
        return [
            RoundDifferentialDTO(
                played_on=item.played_on,
                differential=self._differentials.differential(item.played_round),
                source_id=item.source_id,
                competition_id=item.competition_id,
            )
            for item in await self._collect_rounds(user_id, None, handicap)
            if item.played_round is not None
        ]

    async def _collect_quick_match_rounds(
        self,
        user_id: UserId,
        golf_course_id: GolfCourseId | None,
        profile_handicap: float | None,
    ) -> list[_ComputableRound]:
        """
        Vueltas rápidas computables del jugador.

        Solo entran las partidas terminadas con la tarjeta entera: una vuelta a
        medias no se puede comparar con una completa, y con el campo borrado no
        hay ni pares contra los que medirla.

        `list_for_stats` descarta dos cosas distintas, ambas por participante
        —una partida que A excluyó sigue contando para B—: las que el usuario
        ocultó de su historial (#127) y las que dejó fuera de sus estadísticas
        con el ojo (BE #242). Esas reglas se heredan del repositorio en vez de
        reimplementarse aquí, y por eso esto NO puede volver a `list_for_user`:
        ese método sí devuelve las excluidas, porque el historial las enseña
        marcadas, y usarlo aquí las metería otra vez en la media sin que nada
        fallara.

        FOURSOMES se queda fuera: la pareja juega UNA bola a golpes alternos,
        así que ninguno de los dos ha jugado esa vuelta entera y no dice a qué
        nivel juega ninguno. Además la bola se guarda a nombre de un solo
        participante, así que contarla metía una vuelta de 18 hoyos —con el
        hándicap individual de ese— en la media y en el diferencial WHS de uno
        de los compañeros, mientras la del otro se caía por vacía: dos
        estadísticas distintas de una sola bola compartida.
        """
        results: list[_ComputableRound] = []

        async with self._quick_match_uow, self._golf_course_uow:
            matches = await self._quick_match_uow.quick_matches.list_for_stats(
                user_id, status=QuickMatchStatus.COMPLETED, limit=MAX_ROUNDS_AGGREGATED
            )
            candidates = [
                (match, participant)
                for match in matches
                if (golf_course_id is None or match.golf_course_id == golf_course_id)
                and match.match_format != MatchFormat.FOURSOMES
                and (participant := self._find_participant(match, user_id)) is not None
            ]
            # Campos y golpes de todas de una vez: un número fijo de consultas
            # por mucho historial que tenga (tabla del 22 oct 2026, M)
            courses, scores_by_match = await self._quick_match_courses_and_scores(
                [match for match, _ in candidates]
            )

            for match, participant in candidates:
                course = courses.get(match.golf_course_id)
                if course is None:
                    continue

                scores = scores_by_match.get(match.id, [])
                # El score nulo (la raya: hoyo recogido) NO se filtra, a
                # diferencia del camino de competicion de mas abajo: en partida
                # rapida es un hoyo jugado, y el calculador lo computa como
                # doble bogey neto, que es lo que el WHS manda anotar en un hoyo
                # sin terminar. Filtrarlo aqui haria que la vuelta entera dejase
                # de ser computable por un hoyo que si se jugo.
                scores_by_hole = {
                    score.hole_number: score.score
                    for score in scores
                    if score.participant_id == participant.participant_id
                }
                played = self._computable_holes(
                    scores_by_hole, self._hole_card(course, participant)
                )
                if played is None:
                    continue

                holes = [HoleSetup(hole.number, hole.par, hole.stroke_index) for hole in played]
                # Son DOS hándicaps distintos y no se pueden compartir:
                #
                # - La media de la casa usa el hándicap de juego de su barra al
                #   100 % (BE #513), para medir igual cualquier formato. «Tu
                #   vuelta» del historial ya no: lleva el allowance de la
                #   partida (Agustín, 24 oct 2026), así que pueden diferir a
                #   propósito. En una partida scratch sale 0.
                # - El diferencial WHS de más abajo usa siempre el índice
                #   efectivo, scratch o no: ahí el hándicap solo sirve para el
                #   tope de doble bogey neto del Adjusted Gross Score, que es
                #   parte de la fórmula WHS y no depende de cómo se jugara.
                effective_handicap = participant.effective_handicap(profile_handicap)
                # Ya lleva dentro la barra y el 100 %: por eso al calculador no
                # se le pasa ni barra ni allowance
                playing_handicap = own_playing_handicap(
                    match, participant, effective_handicap, course
                )
                totals = self._calculator.compute_participant_totals(
                    handicap=playing_handicap,
                    holes=holes,
                    scores_by_hole=scores_by_hole,
                    # La media junta partidas rápidas y torneo: si solo una de
                    # las dos topara los hoyos malos, no serían comparables
                    cap_at_net_double_bogey=True,
                )
                results.append(
                    _ComputableRound(
                        played_on=match.played_at.date(),
                        to_par=self._to_eighteen(totals.to_par, len(played)),
                        played_round=self._to_played_round(
                            course=course,
                            holes=holes,
                            scores_by_hole=scores_by_hole,
                            handicap=effective_handicap,
                            tee_color=participant.tee_color,
                            tee_gender=participant.tee_gender,
                        ),
                        holes=self._quick_match_hole_outcomes(
                            holes=holes,
                            scores_by_hole=scores_by_hole,
                            playing_handicap=playing_handicap,
                        ),
                        golf_course_id=str(course.id) if course is not None else None,
                        golf_course_name=str(course.name) if course is not None else None,
                        source_id=str(match.id.value),
                    )
                )

        return results

    async def _collect_competition_rounds(
        self,
        user_id: UserId,
        matches: list[Match],
        rounds_by_match: Mapping[MatchId, Round | None],
        scorecards: Mapping[MatchId, list[HoleScore]],
        profile_handicap: float | None,
        scratch_competitions: set[CompetitionId],
    ) -> list[_ComputableRound]:
        """
        Vueltas de torneo computables del jugador.

        En match play también firmas una tarjeta con tus golpes, y esa tarjeta
        dice a qué nivel jugaste tan bien como la de una vuelta de medal. La
        excepción es FOURSOMES: ahí la pareja juega UNA bola a golpes alternos,
        la tarjeta no son los golpes de ninguno de los dos por separado y no
        entra ni en la media ni en el diferencial WHS. Solo entran las que estén
        enteras.

        Se usa `own_score`, no el `net_score` de la entidad: ese solo se calcula
        cuando el marcador ha validado el hoyo, así que media tarjeta legítima
        se quedaría fuera por no haberse cerrado la validación cruzada.

        Los golpes son los de la vuelta propia, no los del partido (BE #517):
        en match play el partido reparte la DIFERENCIA con el rival, y el de
        menos hándicap entraba a bruto en la misma media en la que sus partidas
        rápidas entran con su hándicap de juego al 100 %.
        """
        results: list[_ComputableRound] = []

        async with self._golf_course_uow:
            courses = await self._courses_by_id(
                {
                    course_id
                    for match in matches
                    if (course_id := self._match_course(match, rounds_by_match)) is not None
                }
            )
            for match in matches:
                round_ = rounds_by_match.get(match.id)
                course_id = self._match_course(match, rounds_by_match)
                if round_ is None or course_id is None:
                    continue
                if round_.match_format == MatchFormat.FOURSOMES:
                    continue
                course = courses.get(course_id)
                if course is None:
                    continue

                tournament_round = self._tournament_round(
                    course=course,
                    round_=round_,
                    player=self._find_match_player(match, user_id),
                    hole_scores=scorecards.get(match.id, []),
                    profile_handicap=profile_handicap,
                    scratch=round_.competition_id in scratch_competitions,
                    source_id=str(match.id.value),
                )
                if tournament_round is not None:
                    results.append(tournament_round)

        return results

    def _tournament_round(
        self,
        course: GolfCourse,
        round_: Round,
        player: TournamentPlayer | None,
        hole_scores: Sequence[HoleScore | _ValidatedHole],
        profile_handicap: float | None,
        scratch: bool,
        source_id: str,
    ) -> _ComputableRound | None:
        """
        La vuelta de un jugador en un torneo, o None si su tarjeta no forma una.

        La comparten el partido de la Ryder y el grupo de stroke play (L10): las
        dos se miden igual —la vuelta propia, con el índice que guardó el torneo
        y su barra— y no puede haber dos copias de esa cuenta.
        """
        hole_card = self._hole_card(course, player)
        playing_handicap = tournament_personal_handicap(
            course, player, profile_handicap, scratch=scratch
        )
        outcomes = self._competition_hole_outcomes(hole_scores, hole_card, playing_handicap)
        if outcomes is None:
            return None
        to_par = self._to_eighteen(sum(outcome.net_to_par for outcome in outcomes), len(outcomes))

        # Por `own_submitted`, no por si hay número: la raya (hoyo recogido)
        # está anotada y sin número, y el calculador la cuenta como doble
        # bogey. Filtrándola, un solo hoyo recogido dejaba la vuelta entera
        # fuera de la media y del diferencial.
        scores_by_hole = {
            hole_score.hole_number: hole_score.own_score
            for hole_score in hole_scores
            if hole_score.own_submitted
        }
        # El diferencial mide los mismos hoyos que la media, no el campo
        # entero: en media vuelta, los otros nueve no se jugaron
        played = self._computable_holes(scores_by_hole, hole_card) or []
        holes = [HoleSetup(hole.number, hole.par, hole.stroke_index) for hole in played]
        return _ComputableRound(
            played_on=round_.round_date,
            to_par=to_par,
            played_round=self._to_played_round(
                course=course,
                holes=holes,
                scores_by_hole=scores_by_hole,
                # El torneo guardó el hándicap del jugador cuando se generó: una
                # vuelta de hace meses se mide con el hándicap que tenía
                # entonces, no con el de hoy
                handicap=self._match_player_handicap(player, profile_handicap),
                tee_color=player.tee_color if player else None,
                tee_gender=player.tee_gender if player else None,
            ),
            holes=outcomes,
            golf_course_id=str(course.id) if course is not None else None,
            golf_course_name=str(course.name) if course is not None else None,
            source_id=source_id,
            competition_id=str(round_.competition_id.value),
        )

    async def _collect_stroke_play_rounds(
        self,
        user_id: UserId,
        golf_course_id: GolfCourseId | None,
        profile_handicap: float | None,
    ) -> list[_ComputableRound]:
        """
        Vueltas de stroke play de torneo (grupos de salida) computables (L10).

        Cuenta su tarjeta ENTREGADA de un grupo acabado, con los hoyos
        VALIDADOS (jugador y marcador coinciden), de un torneo ya cerrado:

        - Ni el no presentado ni el retirado: no entregaron vuelta.
        - El torneo, cerrado: hasta entonces el organizador aún puede corregir
          tarjetas, y un torneo en juego o cancelado no se ha jugado todavía
          (el mismo criterio que «campo nuevo» y «primer torneo»).

        Todo por lotes: grupos, golpes, rondas, torneos y campos, una consulta
        de cada, sean cuantos sean los grupos.
        """
        async with self._competition_uow:
            uow = self._competition_uow
            groups = [
                group
                for group in await uow.partidas.completadas_de_jugadores([user_id])
                if group.estados_de_tarjeta.get(user_id) == EstadoDeTarjeta.ENTREGADA
            ]
            if not groups:
                return []
            rounds = {
                r.id: r for r in await uow.rounds.find_by_ids(list({g.round_id for g in groups}))
            }
            competitions = {
                c.id: c
                for c in await uow.competitions.find_by_ids(
                    list({g.competition_id for g in groups})
                )
            }
            strokes = await uow.golpes_de_partida.de_las_partidas([g.id for g in groups])

        validated = _validated_by_group(strokes, user_id)
        countable = _countable_groups(groups, rounds, competitions, golf_course_id)
        if not countable:
            return []

        async with self._golf_course_uow:
            courses = {
                c.id: c
                for c in await self._golf_course_uow.golf_courses.find_by_ids(
                    list({round_.golf_course_id for _, round_, _ in countable})
                )
            }

        return self._tournament_rounds(countable, courses, validated, user_id, profile_handicap)

    def _tournament_rounds(
        self,
        countable: list[tuple[Partida, Round, Competition]],
        courses: dict[GolfCourseId, GolfCourse],
        validated: dict[PartidaId, list[_ValidatedHole]],
        user_id: UserId,
        profile_handicap: float | None,
    ) -> list[_ComputableRound]:
        """Cada grupo contable convertido en vuelta, si su campo y su foto existen."""
        results = []
        for group, round_, competition in countable:
            course = courses.get(round_.golf_course_id)
            snapshot = next((j for j in group.jugadores if j.user_id == user_id), None)
            if course is None or snapshot is None:
                continue
            tournament_round = self._tournament_round(
                course=course,
                round_=round_,
                player=_GroupPlayer(snapshot.handicap, snapshot.tee_color, snapshot.tee_gender),
                hole_scores=validated.get(group.id, []),
                profile_handicap=profile_handicap,
                scratch=is_scratch(competition),
                source_id=str(group.id.value),
            )
            if tournament_round is not None:
                results.append(tournament_round)
        return results

    # ==================== Diferenciales ====================

    def _to_played_round(
        self,
        course: GolfCourse,
        holes: list[HoleSetup],
        scores_by_hole: dict[int, int | None],
        handicap: float | None,
        tee_color: TeeColor | None,
        tee_gender: Gender | None,
    ) -> PlayedRound | None:
        """
        La vuelta convertida en materia prima para el diferencial, o None.

        El Adjusted Gross Score se recalcula con el Course Handicap en lugar de
        reaprovechar el de la media. La media es una métrica de la casa y usa el
        hándicap de juego de la vuelta propia (BE #513); el diferencial pretende
        ser WHS, que parte siempre del índice y de la barra y no del allowance.
        """
        tee_rating = self._tee_rating(course, tee_color, tee_gender)
        if tee_rating is None:
            return None

        totals = self._calculator.compute_participant_totals(
            handicap=handicap,
            holes=holes,
            scores_by_hole=scores_by_hole,
            tee_rating=tee_rating,
            allowance_percentage=COURSE_HANDICAP_ALLOWANCE,
            cap_at_net_double_bogey=True,
        )
        # Media vuelta se lleva a 18 duplicando los golpes ajustados, y se mide
        # contra el rating de 18 tal cual. Es lo mismo que medir los nueve
        # contra la mitad del rating y luego doblar el diferencial —
        # `2 x (113/S) x (AGS9 - CR/2)` es `(113/S) x (2·AGS9 - CR)`— pero sin
        # construir un `TeeRating` con un CR de 35.9 y un par de 36, que su
        # propia validación rechaza por estar fuera de los límites del WHS.
        # La aproximación está en dar por hecho que los nueve jugados valen la
        # mitad del campo; sin ratings de nueve hoyos no hay forma de afinarlo.
        return PlayedRound(
            adjusted_gross_score=self._to_eighteen(totals.adjusted_gross_strokes, len(holes)),
            tee_rating=tee_rating,
        )

    @staticmethod
    def _tee_rating(
        course: GolfCourse, tee_color: TeeColor | None, tee_gender: Gender | None
    ) -> TeeRating | None:
        """
        Ratings del tee que se jugó, o None si no se puede saber.

        Los resuelve la misma pieza que reparte los golpes (BE #165): misma
        reserva a la barra sin género, misma barra cuando hay dos repetidas y
        el mismo par (el de la barra, o el del campo si el suyo no cabe en el
        WHS). Antes había aquí una copia que buscaba la barra exacta, y una
        vuelta desde una barra sin género se quedaba sin diferencial.

        Un tee cuyos ratings no entran en los límites del WHS devuelve None en
        lugar de propagar el error: una estadística no es motivo para tumbar la
        respuesta entera.
        """
        return StrokeContextBuilder.build(course).rating_for(tee_color, tee_gender)

    # ==================== Lectura de tarjetas ====================

    @staticmethod
    def _computable_holes(
        scores_by_hole: Mapping[int, object], hole_card: list[Hole]
    ) -> list[Hole] | None:
        """
        Los hoyos que forman una vuelta computable, o None si no forman ninguna.

        La regla vive en `shared` porque el feed de logros (BE #175) tiene que
        aplicar exactamente la misma: una tarjeta que no vale para la media
        tampoco vale para presumir.
        """
        return countable_holes(scores_by_hole, hole_card)

    @staticmethod
    def _to_eighteen(value: int, holes_played: int) -> int:
        """
        Lleva a la escala de 18 lo que se jugó en media vuelta.

        Sin esto, mezclar un +3 de nueve hoyos con un +6 de dieciocho daría una
        media que no significa nada, y jugar medias vueltas parecería mejorar el
        juego. Duplicar es una aproximación —los nueve de ida y los de vuelta no
        tienen por qué ser igual de difíciles—, pero es la que mantiene todas
        las vueltas hablando en la misma escala.
        """
        return value * 2 if holes_played == HALF_ROUND_HOLES else value

    # ==================== Lectura por lotes (M) ====================
    #
    # Cada fuente se lee de una vez y no una por partida: el panel hace un
    # número fijo de consultas, tenga el historial que tenga (tabla del 22 oct
    # 2026, M). Lo que se calcula con lo leído no cambia.

    async def _quick_match_courses_and_scores(
        self, matches: list[QuickMatch]
    ) -> tuple[dict[GolfCourseId, GolfCourse], dict[QuickMatchId, list[QuickMatchHoleScore]]]:
        """Los campos y los golpes de esas partidas rápidas, en dos consultas."""
        if not matches:
            return {}, {}
        courses = await self._courses_by_id({match.golf_course_id for match in matches})
        scores_by_match: dict[QuickMatchId, list[QuickMatchHoleScore]] = {}
        for score in await self._quick_match_uow.quick_match_hole_scores.find_by_matches(
            [match.id for match in matches]
        ):
            scores_by_match.setdefault(score.quick_match_id, []).append(score)
        return courses, scores_by_match

    async def _courses_by_id(self, course_ids: set[GolfCourseId]) -> dict[GolfCourseId, GolfCourse]:
        """Los campos de una vez; uno borrado no está, y quien lo pida recibe None."""
        if not course_ids:
            return {}
        courses = await self._golf_course_uow.golf_courses.find_by_ids(list(course_ids))
        return {course.id: course for course in courses}

    async def _scorecards(
        self, matches: list[Match], user_id: UserId
    ) -> dict[MatchId, list[HoleScore]]:
        """La tarjeta del jugador en cada partido, en una consulta."""
        if not matches:
            return {}
        by_match: dict[MatchId, list[HoleScore]] = {match.id: [] for match in matches}
        for hole_score in await self._competition_uow.hole_scores.find_by_matches_and_player(
            [match.id for match in matches], user_id
        ):
            by_match.setdefault(hole_score.match_id, []).append(hole_score)
        return by_match

    async def _rounds_by_match(self, matches: list[Match]) -> dict[MatchId, Round | None]:
        """
        La ronda de cada partido, todas en una consulta.

        Hace falta para tres cosas que el partido no sabe por sí solo: en qué
        campo se jugó, con qué pares se compara su tarjeta y qué día fue.
        """
        if not matches:
            return {}
        round_ids = list({match.round_id for match in matches})
        rounds = {r.id: r for r in await self._competition_uow.rounds.find_by_ids(round_ids)}
        return {match.id: rounds.get(match.round_id) for match in matches}

    async def _scratch_competitions(
        self, rounds_by_match: Mapping[MatchId, Round | None]
    ) -> set[CompetitionId]:
        """Las competiciones scratch de esas rondas: ahí la vuelta propia va sin golpes."""
        competition_ids = list({r.competition_id for r in rounds_by_match.values() if r})
        if not competition_ids:
            return set()
        competitions = await self._competition_uow.competitions.find_by_ids(competition_ids)
        return {c.id for c in competitions if is_scratch(c)}

    @staticmethod
    def _match_course(
        match: Match, rounds_by_match: Mapping[MatchId, Round | None]
    ) -> GolfCourseId | None:
        round_ = rounds_by_match.get(match.id)
        return round_.golf_course_id if round_ is not None else None

    def _competition_hole_outcomes(
        self,
        hole_scores: Sequence[HoleScore | _ValidatedHole],
        hole_card: list[Hole],
        playing_handicap: int | None,
    ) -> list[HoleOutcome] | None:
        """
        Los hoyos de una tarjeta de competición, o None si no forman vuelta.

        Es el mismo recorrido que alimenta la media —de hecho la media se suma
        de aquí— para que el desglose (BE #168) no mida sobre otros hoyos ni con
        otro tope que el titular del panel.

        Los golpes son los de su hándicap de juego personal sobre el índice de
        dificultad de su barra, no los guardados en el hoyo: esos son los del
        partido, la diferencia con el rival (BE #517).
        """
        strokes_basis = None if playing_handicap is None else Decimal(playing_handicap)
        scored = {
            hole_score.hole_number: hole_score
            for hole_score in hole_scores
            if hole_score.own_submitted
        }
        played = self._computable_holes(scored, hole_card)
        if played is None:
            return None

        outcomes = []
        for hole in played:
            hole_score = scored[hole.number]
            strokes_received = self._calculator.allocate_strokes(strokes_basis, hole.stroke_index)
            if hole_score.own_score is None:
                # La raya: su doble bogey NETO, `par + 2 + golpes recibidos`,
                # de bruto y en lo computable (Agustin, 23 oct 2026)
                gross = computable = self._calculator.net_double_bogey(hole.par, strokes_received)
            else:
                gross = hole_score.own_score
                computable = self._calculator.adjusted_gross(
                    hole_score.own_score, hole.par, strokes_received
                )
            outcomes.append(
                HoleOutcome(
                    number=hole.number,
                    par=hole.par,
                    gross=gross,
                    adjusted_gross=computable,
                    strokes_received=strokes_received,
                )
            )

        return outcomes

    def _quick_match_hole_outcomes(
        self,
        holes: list[HoleSetup],
        scores_by_hole: dict[int, int | None],
        playing_handicap: int | None,
    ) -> list[HoleOutcome]:
        """
        Los hoyos de una partida rápida, con el mismo tope que la media.

        Aquí los golpes recibidos SÍ se calculan, porque en partida rápida el
        reparto no se guarda hoyo a hoyo: sale del hándicap de juego (con su
        barra ya dentro) y del índice de dificultad, exactamente
        como al puntuar.

        Se usa el calculador por sus métodos públicos y no se toca: su reparto
        vive en el arnés de paridad con el frontend, y cambiarlo obliga a
        regenerar el JSON de referencia.

        La raya —clave presente con valor None, el hoyo recogido— vale doble
        bogey neto, que es lo que el WHS manda anotar en un hoyo sin terminar,
        también en el bruto.
        Un hoyo que nadie tocó no está en `scores_by_hole` y no entra.
        """
        strokes_basis = None if playing_handicap is None else Decimal(playing_handicap)

        outcomes = []
        for hole in holes:
            if hole.hole_number not in scores_by_hole:
                continue

            strokes_received = self._calculator.allocate_strokes(strokes_basis, hole.stroke_index)
            score = scores_by_hole[hole.hole_number]
            if score is None:
                gross = computable = self._calculator.net_double_bogey(hole.par, strokes_received)
            else:
                gross = score
                computable = self._calculator.adjusted_gross(score, hole.par, strokes_received)
            outcomes.append(
                HoleOutcome(
                    number=hole.hole_number,
                    par=hole.par,
                    gross=gross,
                    adjusted_gross=computable,
                    strokes_received=strokes_received,
                )
            )

        return outcomes

    # ==================== Jugadores y hándicaps ====================

    @staticmethod
    def _hole_card(
        course: GolfCourse | None,
        player: TournamentPlayer | QuickMatchParticipant | None,
    ) -> list[Hole]:
        """
        Tarjeta de la barra que juega ese jugador.

        El par y el índice son de la barra: puntuar con la tarjeta de referencia
        del campo mide a quien no juega la primera contra un par que no es el
        suyo. Sin campo o sin barra elegida cae a la de referencia, que es lo
        único que hay.
        """
        if course is None:
            return []
        if player is None:
            # El jugador puede no aparecer en el partido; el resto del cálculo
            # ya lo contempla y sigue con lo que haya.
            return course.reference_card
        return course.hole_card_for(player.tee_color, player.tee_gender)

    @staticmethod
    def _find_participant(match: QuickMatch, user_id: UserId) -> QuickMatchParticipant | None:
        return next(
            (p for p in match.participants if p.user_id is not None and p.user_id == user_id),
            None,
        )

    @staticmethod
    def _find_match_player(match: Match, user_id: UserId) -> MatchPlayer | None:
        """El jugador dentro del partido, mire en el equipo que mire."""
        return match.find_player(user_id)

    @staticmethod
    def _match_player_handicap(
        player: TournamentPlayer | None, profile_handicap: float | None
    ) -> float | None:
        """El índice con el que jugó el partido de torneo: ver `tournament_index`."""
        index = tournament_index(player, profile_handicap)
        return None if index is None else float(index)

    # ==================== Agregación ====================

    @staticmethod
    def _average_to_par(rounds_to_par: list[int]) -> float | None:
        """None sin rondas: no hay media que dar, que no es una media de cero."""
        if not rounds_to_par:
            return None
        return round(sum(rounds_to_par) / len(rounds_to_par), 1)

    @staticmethod
    def _as_float(value: Decimal | None) -> float | None:
        return float(value) if value is not None else None


def _validated_by_group(
    strokes: list[GolpeDePartida], user_id: UserId
) -> dict[PartidaId, list[_ValidatedHole]]:
    """Los hoyos VALIDADOS del jugador, por grupo de salida."""
    validated: dict[PartidaId, list[_ValidatedHole]] = {}
    for stroke in strokes:
        if stroke.user_id == user_id and stroke.validado:
            validated.setdefault(stroke.partida_id, []).append(
                _ValidatedHole(stroke.hoyo, stroke.golpes_validados)
            )
    return validated


def _countable_groups(
    groups: list[Partida],
    rounds: dict[RoundId, Round],
    competitions: dict[CompetitionId, Competition],
    golf_course_id: GolfCourseId | None,
) -> list[tuple[Partida, Round, Competition]]:
    """Los grupos de un torneo cerrado (y del campo pedido), los más recientes primero."""
    countable = []
    for group in groups:
        round_ = rounds.get(group.round_id)
        competition = competitions.get(group.competition_id)
        if round_ is None or competition is None:
            continue
        if competition.status != CompetitionStatus.COMPLETED:
            continue
        if golf_course_id is not None and round_.golf_course_id != golf_course_id:
            continue
        countable.append((group, round_, competition))
    countable.sort(key=lambda item: item[1].round_date, reverse=True)
    return countable[:MAX_ROUNDS_AGGREGATED]
