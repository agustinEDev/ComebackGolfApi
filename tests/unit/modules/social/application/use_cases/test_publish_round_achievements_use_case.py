"""
Tests de la publicacion de logros en el feed (BE #175).

Lo que mas importa aqui: **se publican logros, no actividad**, y solo de vueltas
que cuentan. Una tarjeta incompleta no llega al feed, igual que no llega a las
estadisticas (BE #173/#174), y un jugador que apago la publicacion no aparece.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as InMemoryCompetitionUnitOfWork,
)
from src.modules.golf_course.domain.entities.golf_course import GolfCourse
from src.modules.golf_course.domain.entities.hole import Hole
from src.modules.golf_course.domain.entities.tee import Tee
from src.modules.golf_course.domain.value_objects.course_type import CourseType
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.golf_course.infrastructure.persistence.in_memory.in_memory_golf_course_unit_of_work import (
    InMemoryGolfCourseUnitOfWork,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.entities.quick_match_hole_score import QuickMatchHoleScore
from src.modules.quick_match.domain.value_objects.quick_match_hole_score_id import (
    QuickMatchHoleScoreId,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.infrastructure.persistence.in_memory.in_memory_quick_match_unit_of_work import (
    InMemoryQuickMatchUnitOfWork,
)
from src.modules.social.application.ports.player_course_history_interface import (
    PlayedRound,
    PlayerCourseHistoryInterface,
)
from src.modules.social.application.ports.player_differentials_interface import (
    PlayerDifferentialsInterface,
)
from src.modules.social.application.use_cases.publish_round_achievements_use_case import (
    PublishRoundAchievementsUseCase,
)
from src.modules.social.domain.repositories.activity_event_repository_interface import (
    ActivitySlice,
)
from src.modules.social.domain.services.personal_best import DatedDifferential
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.social.infrastructure.adapters.player_course_history_adapter import (
    PlayerCourseHistoryAdapter,
)
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as InMemoryUserUnitOfWork,
)
from src.shared.domain.value_objects.country_code import CountryCode
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.scoring_format import ScoringFormat

pytestmark = pytest.mark.asyncio

PAR = 4


def _todos(*user_ids) -> ActivitySlice:
    """Todo lo de esos jugadores, de cualquier tipo y visibilidad."""
    return ActivitySlice(user_ids=tuple(user_ids), types=frozenset(ActivityEventType))


class _DifferentialsStub(PlayerDifferentialsInterface):
    """Las vueltas con diferencial de cada jugador, fijadas por el test."""

    def __init__(self, por_jugador: dict | None = None):
        self._por_jugador = por_jugador or {}

    async def round_differentials(self, user_id):
        return self._por_jugador.get(str(user_id.value), [])


def _vuelta(dia, diferencial: str, origen: str = "otra") -> DatedDifferential:
    return DatedDifferential(played_on=dia, differential=Decimal(diferencial), source_id=origen)


class _CourseHistoryFake(PlayerCourseHistoryInterface):
    """
    Historial de campos en memoria.

    Recuerda cada vuelta que se le pregunta, que es lo que hace el adaptador de
    verdad al consultar partidas rapidas y torneos: la segunda vez que un
    jugador pisa un campo, ya no lo estrena.
    """

    def __init__(self):
        self._vueltas: set = set()
        # El historial de verdad sobre las uows del test: devuelve tambien la
        # vuelta que se publica, que es de donde cuelga el logro (22 oct 2026)
        self.real: PlayerCourseHistoryInterface | None = None

    def registra(self, user_id, golf_course_id: str, match_id: str) -> None:
        self._vueltas.add((user_id, golf_course_id, match_id))

    async def played_rounds(self, user_ids):
        reales = await self.real.played_rounds(user_ids) if self.real else []
        # Lo registrado se jugo hace mucho: es lo mas antiguo
        return reales + [
            PlayedRound(
                user_id=usuario,
                golf_course_id=campo,
                instant=datetime(2000, 1, 1),
                source_id=partida,
                holes_played=18,
            )
            for usuario, campo, partida in self._vueltas
            if usuario in set(user_ids)
        ]


@pytest.fixture
def social_uow():
    return InMemorySocialUnitOfWork()


@pytest.fixture
def qm_uow():
    return InMemoryQuickMatchUnitOfWork()


@pytest.fixture
def golf_course_uow():
    return InMemoryGolfCourseUnitOfWork()


@pytest.fixture
def user_uow():
    return InMemoryUserUnitOfWork()


async def _create_user(user_uow, share_activity: bool = True) -> User:
    user = User.create(
        first_name="Test",
        last_name="User",
        email_str=f"feed_{uuid4().hex[:8]}@test.com",
        plain_password="SecureP@ssw0rd123",
    )
    if not share_activity:
        user.set_activity_sharing(False)
    async with user_uow:
        await user_uow.users.save(user)
    return user


async def _create_course(golf_course_uow, creator_id, name: str = "Test Golf Club"):
    """Campo de par 72: 18 hoyos de par 4."""
    course = GolfCourse.create(
        name=name,
        country_code=CountryCode("ES"),
        course_type=CourseType.STANDARD_18,
        creator_id=creator_id,
        tees=[
            Tee(
                color=TeeColor.YELLOW,
                gender=Gender.MALE,
                identifier="Yellow",
                course_rating=70.0,
                slope_rating=125,
            ),
            Tee(
                color=TeeColor.WHITE,
                gender=Gender.MALE,
                identifier="White",
                course_rating=72.0,
                slope_rating=130,
            ),
        ],
        holes=[Hole(number=i, par=PAR, stroke_index=i) for i in range(1, 19)],
    )
    course.approve()
    async with golf_course_uow:
        await golf_course_uow.golf_courses.save(course)
    return course


async def _played_match(
    qm_uow,
    course,
    user,
    *,
    scores_by_hole: dict | None = None,
    others=(),
    complete: bool = True,
    tee_color: TeeColor = TeeColor.YELLOW,
    tee_gender: Gender = Gender.MALE,
    scoring_format: ScoringFormat = ScoringFormat.MEDAL,
):
    """Una partida rapida terminada con la vuelta anotada."""
    match = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=user.id,
        golf_course_id=course.id,
        scoring_format=scoring_format,
        creator_tee_color=tee_color,
        creator_tee_gender=tee_gender,
    )
    for participant in others:
        match.add_participant(participant)

    creator_participant_id = match.participants[0].participant_id
    match.start(scorer_ids=[creator_participant_id])
    if complete:
        match.complete()

    tarjeta = scores_by_hole or dict.fromkeys(range(1, 19), PAR)

    async with qm_uow:
        await qm_uow.quick_matches.add(match)
        for participant in match.participants:
            for hole_number, strokes in tarjeta.items():
                await qm_uow.quick_match_hole_scores.add(
                    QuickMatchHoleScore(
                        id=QuickMatchHoleScoreId.generate(),
                        quick_match_id=match.id,
                        hole_number=hole_number,
                        participant_id=participant.participant_id,
                        score=strokes,
                        recorded_by_participant_id=creator_participant_id,
                    )
                )
        await qm_uow.commit()

    return match


def _use_case(social_uow, qm_uow, golf_course_uow, user_uow, differentials=None, history=None):
    return PublishRoundAchievementsUseCase(
        social_uow=social_uow,
        quick_match_uow=qm_uow,
        golf_course_uow=golf_course_uow,
        user_uow=user_uow,
        differentials=differentials or _DifferentialsStub(),
        history=_con_historial_real(history or _CourseHistoryFake(), qm_uow, golf_course_uow),
    )


def _con_historial_real(history, qm_uow, golf_course_uow):
    if isinstance(history, _CourseHistoryFake) and history.real is None:
        history.real = PlayerCourseHistoryAdapter(
            qm_uow, InMemoryCompetitionUnitOfWork(), golf_course_uow
        )
    return history


async def _feed_de(social_uow, user):
    async with social_uow:
        return await social_uow.activity_events.find_in([_todos(user.id)], limit=50)


class TestQueSePublica:
    async def test_agrupa_los_birdies_de_la_vuelta_en_una_sola_entrada(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given una vuelta con tres birdies / When se publica / Then hay una
        entrada que dice tres, no tres entradas empujandose en el feed.
        """
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        tarjeta = dict.fromkeys(range(1, 19), PAR)
        for hoyo in (1, 5, 9):
            tarjeta[hoyo] = PAR - 1
        match = await _played_match(qm_uow, course, user, scores_by_hole=tarjeta)

        await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(str(match.id.value))

        eventos = await _feed_de(social_uow, user)
        birdies = [e for e in eventos if e.type == ActivityEventType.BIRDIE]
        assert len(birdies) == 1
        assert birdies[0].payload["count"] == 3
        assert birdies[0].payload["holes"] == [1, 5, 9]

    async def test_un_hoyo_en_uno_no_se_cuenta_ademas_como_eagle(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """Given un hoyo en uno en un par 4 / When se publica / Then va una vez."""
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        tarjeta = dict.fromkeys(range(1, 19), PAR)
        tarjeta[7] = 1
        match = await _played_match(qm_uow, course, user, scores_by_hole=tarjeta)

        await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(str(match.id.value))

        tipos = [e.type for e in await _feed_de(social_uow, user)]
        assert ActivityEventType.HOLE_IN_ONE in tipos
        assert ActivityEventType.EAGLE_OR_BETTER not in tipos

    async def test_una_vuelta_sin_nada_que_contar_no_publica(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given una vuelta de pares en un campo ya conocido / When se publica /
        Then el feed no se entera: jugar bien sin destacar no es noticia.
        """
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        anterior = await _played_match(qm_uow, course, user)
        match = await _played_match(qm_uow, course, user)
        history = _CourseHistoryFake()
        history.registra(user.id, str(course.id.value), str(anterior.id.value))

        publicados = await _use_case(
            social_uow, qm_uow, golf_course_uow, user_uow, history=history
        ).execute(str(match.id.value))

        assert publicados == 0

    async def test_estrenar_campo_se_publica_solo_la_primera_vez(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """Given dos vueltas en el mismo campo / When se publican / Then solo la primera estrena."""
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        history = _CourseHistoryFake()
        use_case = _use_case(social_uow, qm_uow, golf_course_uow, user_uow, history=history)

        primera = await _played_match(qm_uow, course, user)
        await use_case.execute(str(primera.id.value))
        history.registra(user.id, str(course.id.value), str(primera.id.value))
        segunda = await _played_match(qm_uow, course, user)
        await use_case.execute(str(segunda.id.value))

        estrenos = [
            e for e in await _feed_de(social_uow, user) if e.type == ActivityEventType.NEW_COURSE
        ]
        assert len(estrenos) == 1
        assert estrenos[0].source_match_id == str(primera.id.value)

    async def test_publica_record_personal_cuando_baja_su_mejor_diferencial(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given una vuelta que mejora la marca de los dias anteriores /
        When se publica / Then sale el record con el anterior y el nuevo.
        """
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        match = await _played_match(qm_uow, course, user)
        hoy = match.created_at.date()
        differentials = _DifferentialsStub(
            {
                str(user.id.value): [
                    _vuelta(hoy, "12.4", str(match.id.value)),
                    _vuelta(hoy - timedelta(days=3), "15.1"),
                ]
            }
        )

        await _use_case(social_uow, qm_uow, golf_course_uow, user_uow, differentials).execute(
            str(match.id.value)
        )

        records = [
            e for e in await _feed_de(social_uow, user) if e.type == ActivityEventType.PERSONAL_BEST
        ]
        assert len(records) == 1
        assert records[0].payload["differential"] == "12.4"
        assert records[0].payload["previous_best"] == "15.1"

    async def test_no_publica_record_si_no_mejoro(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """Given una vuelta que no baja su mejor marca / When se publica / Then no hay record."""
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        match = await _played_match(qm_uow, course, user)
        hoy = match.created_at.date()
        differentials = _DifferentialsStub(
            {
                str(user.id.value): [
                    _vuelta(hoy, "15.1", str(match.id.value)),
                    _vuelta(hoy - timedelta(days=3), "15.1"),
                ]
            }
        )

        await _use_case(social_uow, qm_uow, golf_course_uow, user_uow, differentials).execute(
            str(match.id.value)
        )

        tipos = [e.type for e in await _feed_de(social_uow, user)]
        assert ActivityEventType.PERSONAL_BEST not in tipos

    async def test_la_primera_vuelta_con_diferencial_no_es_un_record(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given un jugador sin diferencial previo / When cierra su primera vuelta /
        Then no se anuncia como record: es el punto de partida.
        """
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        match = await _played_match(qm_uow, course, user)
        differentials = _DifferentialsStub(
            {str(user.id.value): [_vuelta(match.created_at.date(), "15.1", str(match.id.value))]}
        )

        await _use_case(social_uow, qm_uow, golf_course_uow, user_uow, differentials).execute(
            str(match.id.value)
        )

        tipos = [e.type for e in await _feed_de(social_uow, user)]
        assert ActivityEventType.PERSONAL_BEST not in tipos

    async def test_a_later_round_is_not_the_mark_it_beats(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given una vuelta de otro dia POSTERIOR mejor que esta, ya cerrada /
        When se publica esta / Then el record se mide solo con las anteriores
        (Agustin, 23 oct 2026: «mejorando su 35.6» con un 35.6 de despues).
        """
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        match = await _played_match(qm_uow, course, user)
        hoy = match.created_at.date()
        differentials = _DifferentialsStub(
            {
                str(user.id.value): [
                    _vuelta(hoy + timedelta(days=3), "10.0"),
                    _vuelta(hoy, "12.4", str(match.id.value)),
                    _vuelta(hoy - timedelta(days=3), "15.1"),
                ]
            }
        )

        await _use_case(social_uow, qm_uow, golf_course_uow, user_uow, differentials).execute(
            str(match.id.value)
        )

        [record] = [
            e for e in await _feed_de(social_uow, user) if e.type == ActivityEventType.PERSONAL_BEST
        ]
        assert record.payload["previous_best"] == "15.1"
        assert record.payload["differential"] == "12.4"


class TestQuienPublica:
    async def test_publica_para_todos_los_participantes_con_cuenta(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given dos jugadores registrados en la partida / When se publica / Then
        cada uno tiene su entrada: el birdie es de quien lo hizo.
        """
        creador = await _create_user(user_uow)
        amigo = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, creador.id)
        tarjeta = dict.fromkeys(range(1, 19), PAR)
        tarjeta[3] = PAR - 1
        match = await _played_match(
            qm_uow,
            course,
            creador,
            scores_by_hole=tarjeta,
            others=[QuickMatchParticipant.for_user(amigo.id)],
        )

        await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(str(match.id.value))

        assert [e.type for e in await _feed_de(social_uow, creador)].count(
            ActivityEventType.BIRDIE
        ) == 1
        assert [e.type for e in await _feed_de(social_uow, amigo)].count(
            ActivityEventType.BIRDIE
        ) == 1

    async def test_con_la_publicacion_apagada_publica_solo_para_el(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        D20a. Given un jugador con la publicacion apagada / When se publica /
        Then sus logros se guardan, pero ocultos a sus amigos: el interruptor
        decide lo que ven los demas, no lo que ve uno de si mismo.
        """
        callado = await _create_user(user_uow, share_activity=False)
        course = await _create_course(golf_course_uow, callado.id)
        match = await _played_match(qm_uow, course, callado)

        publicados = await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(
            str(match.id.value)
        )

        eventos = await _feed_de(social_uow, callado)
        assert publicados == len(eventos) > 0
        assert all(e.visible_to_friends is False for e in eventos)

    async def test_con_la_publicacion_encendida_lo_ven_sus_amigos(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """D20c. Given la publicacion encendida / When se publica / Then es visible a amigos."""
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        match = await _played_match(qm_uow, course, user)

        await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(str(match.id.value))

        eventos = await _feed_de(social_uow, user)
        assert eventos
        assert all(e.visible_to_friends is True for e in eventos)

    async def test_los_invitados_no_generan_eventos(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given una partida con un invitado sin cuenta / When se publica / Then
        solo se publica lo del registrado: el invitado no tiene feed.
        """
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        invitado = QuickMatchParticipant.for_guest(
            first_name="Invitado", last_name="Sin Cuenta", handicap=20.0
        )
        match = await _played_match(qm_uow, course, user, others=[invitado])

        publicados = await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(
            str(match.id.value)
        )

        assert publicados == 1  # solo el NEW_COURSE del registrado


class TestQueNoSePublica:
    async def test_una_tarjeta_incompleta_no_llega_al_feed(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given una vuelta abandonada a los 12 hoyos / When se publica / Then no
        se publica el birdie: si no vale para la media, no vale para presumir.
        Si el «campo nuevo»: piso el campo (Agustin, 22 oct 2026).
        """
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        tarjeta = dict.fromkeys(range(1, 13), PAR)
        tarjeta[3] = PAR - 1
        match = await _played_match(qm_uow, course, user, scores_by_hole=tarjeta)

        publicados = await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(
            str(match.id.value)
        )

        assert publicados == 1
        assert [e.type for e in await _feed_de(social_uow, user)] == [ActivityEventType.NEW_COURSE]

    async def test_media_vuelta_limpia_si_cuenta(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """Given los nueve de ida enteros / When se publica / Then el birdie cuenta."""
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        tarjeta = dict.fromkeys(range(1, 10), PAR)
        tarjeta[2] = PAR - 1
        match = await _played_match(qm_uow, course, user, scores_by_hole=tarjeta)

        await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(str(match.id.value))

        eventos = await _feed_de(social_uow, user)
        birdies = [e for e in eventos if e.type == ActivityEventType.BIRDIE]
        assert len(birdies) == 1
        assert birdies[0].payload["holes_played"] == 9

    async def test_una_partida_sin_terminar_no_publica(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given una partida en juego / When se intenta publicar / Then no se
        publica: los logros salen de vueltas terminadas.
        """
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        match = await _played_match(qm_uow, course, user, complete=False)

        publicados = await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(
            str(match.id.value)
        )

        assert publicados == 0

    async def test_una_partida_que_no_existe_no_rompe(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """Given un id que no existe / When se publica / Then devuelve cero sin fallar."""
        publicados = await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(
            str(uuid4())
        )

        assert publicados == 0


class TestIdempotencia:
    async def test_publicar_dos_veces_la_misma_vuelta_no_duplica(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given una vuelta ya publicada / When se vuelve a procesar / Then el feed
        no crece: es el caso del movil reintentando sobre una conexion mala.
        """
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        tarjeta = dict.fromkeys(range(1, 19), PAR)
        tarjeta[1] = PAR - 1
        match = await _played_match(qm_uow, course, user, scores_by_hole=tarjeta)
        use_case = _use_case(social_uow, qm_uow, golf_course_uow, user_uow)

        await use_case.execute(str(match.id.value))
        await use_case.execute(str(match.id.value))

        eventos = await _feed_de(social_uow, user)
        assert len(eventos) == 2  # BIRDIE + NEW_COURSE, una sola vez cada uno


class TestParPorBarra:
    """
    Un birdie se mide contra el par de la barra que se juega.

    En 25 de los 800 campos federados el par cambia entre barras. Con la
    tarjeta de referencia, a quien juega otra barra se le cuenta como par lo
    que fue birdie — y al revés.
    """

    @staticmethod
    async def _course_with_longer_red(golf_course_uow, creator_id):
        """El hoyo 1 es par 5 desde rojas y par 4 en la tarjeta del campo."""
        course = GolfCourse.create(
            name="Two Cards Club",
            country_code=CountryCode("ES"),
            course_type=CourseType.STANDARD_18,
            creator_id=creator_id,
            tees=[
                Tee(
                    color=TeeColor.YELLOW,
                    gender=Gender.MALE,
                    identifier="Yellow",
                    course_rating=70.0,
                    slope_rating=125,
                    holes=[Hole(number=i, par=PAR, stroke_index=i) for i in range(1, 19)],
                ),
                Tee(
                    color=TeeColor.RED,
                    gender=Gender.FEMALE,
                    identifier="Red",
                    course_rating=72.0,
                    slope_rating=130,
                    holes=[
                        Hole(number=i, par=PAR + 1 if i == 1 else PAR, stroke_index=i)
                        for i in range(1, 19)
                    ],
                ),
            ],
            holes=[Hole(number=i, par=PAR, stroke_index=i) for i in range(1, 19)],
        )
        course.approve()
        async with golf_course_uow:
            await golf_course_uow.golf_courses.save(course)
        return course

    async def test_el_birdie_se_mide_contra_el_par_de_su_barra(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Un 4 en el hoyo 1 es birdie desde rojas (par 5) y solo par desde la
        tarjeta del campo, que es contra la que se medía antes.
        """
        user = await _create_user(user_uow)
        course = await self._course_with_longer_red(golf_course_uow, user.id)
        tarjeta = dict.fromkeys(range(1, 19), PAR)
        match = await _played_match(
            qm_uow,
            course,
            user,
            scores_by_hole=tarjeta,
            tee_color=TeeColor.RED,
            tee_gender=Gender.FEMALE,
        )

        await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(str(match.id.value))

        eventos = await _feed_de(social_uow, user)
        birdies = [e for e in eventos if e.type == ActivityEventType.BIRDIE]
        assert len(birdies) == 1
        assert birdies[0].payload["holes"] == [1]


class _ApagaAlJuzgar(_CourseHistoryFake):
    """
    Apaga la publicacion del jugador mientras se juzga la vuelta: es la carrera
    de quien pulsa el interruptor justo cuando se cierra su partida.
    """

    def __init__(self, user):
        super().__init__()
        self._user = user

    async def played_rounds(self, user_ids):
        self._user.set_activity_sharing(False)
        return await super().played_rounds(user_ids)


class TestCarrerasYFechas:
    async def test_apagar_la_publicacion_antes_de_guardar_deja_el_logro_oculto(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given un jugador que publica al empezar / When apaga la publicacion
        antes de que se guarden sus logros / Then se guardan ocultos: manda el
        interruptor del momento de guardar, no el del principio.
        """
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        match = await _played_match(qm_uow, course, user)

        await _use_case(
            social_uow, qm_uow, golf_course_uow, user_uow, history=_ApagaAlJuzgar(user)
        ).execute(str(match.id.value))

        eventos = await _feed_de(social_uow, user)
        assert eventos
        assert all(e.visible_to_friends is False for e in eventos)

    async def test_los_logros_de_una_publicacion_comparten_fecha(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given una vuelta con varios logros / When se publica / Then todos llevan
        el mismo `published_at`: el cursor desempata por id entre ellos.
        """
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        tarjeta = dict.fromkeys(range(1, 19), PAR)
        tarjeta[1] = PAR - 1
        tarjeta[2] = PAR - 2
        match = await _played_match(qm_uow, course, user, scores_by_hole=tarjeta)

        await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(str(match.id.value))

        eventos = await _feed_de(social_uow, user)
        assert len(eventos) >= 2
        assert len({e.published_at for e in eventos}) == 1

    async def test_l7_los_logros_son_del_dia_que_empezo(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """Creada el viernes para el domingo: el birdie es del domingo (24 oct 2026)."""
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        tarjeta = dict.fromkeys(range(1, 19), PAR)
        tarjeta[1] = PAR - 1
        match = await _played_match(qm_uow, course, user, scores_by_hole=tarjeta)
        match._created_at = datetime(2026, 10, 16, 18, 0)
        match._started_at = datetime(2026, 10, 18, 7, 0)

        await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(str(match.id.value))

        birdies = [
            e for e in await _feed_de(social_uow, user) if e.type == ActivityEventType.BIRDIE
        ]
        assert [e.occurred_at for e in birdies] == [datetime(2026, 10, 18, 7, 0)]

    async def test_l5_con_su_fecha_de_publicacion_todos_salen_ese_dia(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        user = await _create_user(user_uow)
        course = await _create_course(golf_course_uow, user.id)
        tarjeta = dict.fromkeys(range(1, 19), PAR)
        tarjeta[1] = PAR - 1
        match = await _played_match(qm_uow, course, user, scores_by_hole=tarjeta)
        jugada = datetime(2026, 10, 18, 7, 0)

        await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(
            str(match.id.value), published_at=jugada
        )

        eventos = await _feed_de(social_uow, user)
        assert eventos
        assert {e.published_at for e in eventos} == {jugada}


async def test_al_heredar_campo_nuevo_solo_se_publica_para_el_heredero(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given una partida de dos en un campo que los dos pisaban por primera vez,
    sin «campo nuevo» publicado
    When hereda el de una partida borrada SOLO uno de los dos
    Then se publica el suyo y no el del otro: el otro no lo tenia por la partida
    borrada, y republicar sin decir para quien se lo regalaria (26 nov 2026)
    """
    ana = await _create_user(user_uow)
    bea = await _create_user(user_uow)
    course = await _create_course(golf_course_uow, ana.id)
    tarjeta = dict.fromkeys(range(1, 19), PAR)
    match = await _played_match(
        qm_uow,
        course,
        ana,
        scores_by_hole=tarjeta,
        others=[QuickMatchParticipant.for_user(bea.id)],
    )
    caso = _use_case(social_uow, qm_uow, golf_course_uow, user_uow)

    publicados = await caso.republish_new_course(str(match.id.value), only_for=[ana.id])

    assert publicados == 1
    assert [e.type for e in await _feed_de(social_uow, ana)] == [ActivityEventType.NEW_COURSE]
    assert await _feed_de(social_uow, bea) == []


async def test_no_se_publican_logros_de_una_partida_borrada_mientras_tanto(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given una vuelta con birdies, leida y juzgada, cuya partida se borra antes
    de escribir (su jugador la termino y la tiro acto seguido)
    When llega la escritura
    Then no publica nada: los logros quedarian huerfanos (26 nov 2026). La
    partida se vuelve a mirar, con bloqueo, dentro de la transaccion que escribe.
    """
    user = await _create_user(user_uow)
    course = await _create_course(golf_course_uow, user.id)
    tarjeta = dict.fromkeys(range(1, 19), PAR)
    tarjeta[1] = PAR - 1
    match = await _played_match(qm_uow, course, user, scores_by_hole=tarjeta)

    async def _ya_borrada(_quick_match_id):
        return None

    qm_uow.quick_matches.find_by_id_for_update = _ya_borrada

    publicados = await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(
        str(match.id.value)
    )

    assert publicados == 0
    assert await _feed_de(social_uow, user) == []


async def test_una_raya_en_stableford_se_juzga_como_doble_bogey(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    La raya es un hoyo jugado que no da logro (PlayedHole.of, 23 oct 2026): el
    birdie de otro hoyo sale, y la raya no se cuenta como nada mejor.
    """
    user = await _create_user(user_uow)
    course = await _create_course(golf_course_uow, user.id)
    tarjeta: dict = dict.fromkeys(range(1, 19), PAR)
    tarjeta[4] = PAR - 1
    tarjeta[7] = None
    match = await _played_match(
        qm_uow, course, user, scores_by_hole=tarjeta, scoring_format=ScoringFormat.STABLEFORD
    )

    await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(str(match.id.value))

    async with social_uow:
        eventos = await social_uow.activity_events.find_in([_todos(user.id)], limit=50)
    birdies = [e for e in eventos if e.type == ActivityEventType.BIRDIE]
    assert [e.payload.get("holes") for e in birdies] == [[4]]


@pytest.mark.parametrize("terminada_otra_vez", [False, True])
async def test_p1_p2_nothing_from_a_match_reopened_meanwhile(
    social_uow, qm_uow, golf_course_uow, user_uow, terminada_otra_vez
):
    """
    Given una vuelta con birdies, leida terminada, que su creador reabre (y quiza vuelve
          a terminar) antes de escribir
    When llega la escritura
    Then no publica nada: el fin leido ya no es el de la partida (API #146). Si se
         termino otra vez, publica quien la termino
    """
    import copy
    from datetime import timedelta

    user = await _create_user(user_uow)
    course = await _create_course(golf_course_uow, user.id)
    tarjeta = dict.fromkeys(range(1, 19), PAR)
    tarjeta[1] = PAR - 1
    match = await _played_match(qm_uow, course, user, scores_by_hole=tarjeta)
    leida = await qm_uow.quick_matches.find_by_id(match.id)

    async def _reabierta(_quick_match_id):
        otra = copy.deepcopy(leida)
        otra.reopen(otra.finished_at + timedelta(hours=1))
        if terminada_otra_vez:
            otra.complete(otra.reopened_at + timedelta(hours=1))
        return otra

    qm_uow.quick_matches.find_by_id_for_update = _reabierta

    publicados = await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(
        str(match.id.value)
    )

    assert publicados == 0
    assert await _feed_de(social_uow, user) == []


async def test_nothing_for_a_player_who_has_it_in_the_trash(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given una partida con birdies de Ana y de Bea, que Bea tiró a su papelera (la tiró
          terminada, el creador la reabrió y la volvió a terminar)
    When se publican sus logros
    Then los de su tarjeta, solo los de Ana: para Bea la partida ya no existe (revisión
         API #146). Su «campo nuevo» se queda, oculto por la papelera: la partida lo
         sigue reteniendo frente a una vuelta posterior (26 nov 2026)
    """
    ana = await _create_user(user_uow)
    bea = await _create_user(user_uow)
    course = await _create_course(golf_course_uow, ana.id)
    tarjeta = dict.fromkeys(range(1, 19), PAR)
    tarjeta[1] = PAR - 1
    match = await _played_match(
        qm_uow,
        course,
        ana,
        scores_by_hole=tarjeta,
        others=[QuickMatchParticipant.for_user(bea.id)],
    )
    guardada = await qm_uow.quick_matches.find_by_id(match.id)
    guardada.hide_for(guardada.participants[1].participant_id)
    # Se tiró terminada; el creador la reabrió y la volvió a terminar
    guardada.reopen(guardada.finished_at)
    guardada.complete()

    await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(str(match.id.value))

    tarjeta_de = {ActivityEventType.BIRDIE}
    assert {e.type for e in await _feed_de(social_uow, ana)} & tarjeta_de
    assert not {e.type for e in await _feed_de(social_uow, bea)} & tarjeta_de


async def test_a_first_publication_still_goes_to_who_trashed_it(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Nunca reabierta (primera publicación, o republicación al fusionar campos): como
    hasta ahora, sus logros se publican también para quien la tiró; la papelera los
    esconde al leer.
    """
    ana = await _create_user(user_uow)
    bea = await _create_user(user_uow)
    course = await _create_course(golf_course_uow, ana.id)
    tarjeta = dict.fromkeys(range(1, 19), PAR)
    tarjeta[1] = PAR - 1
    match = await _played_match(
        qm_uow,
        course,
        ana,
        scores_by_hole=tarjeta,
        others=[QuickMatchParticipant.for_user(bea.id)],
    )
    guardada = await qm_uow.quick_matches.find_by_id(match.id)
    guardada.hide_for(guardada.participants[1].participant_id)

    await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(str(match.id.value))

    assert ActivityEventType.BIRDIE in {e.type for e in await _feed_de(social_uow, bea)}


async def test_who_trashes_it_between_reading_and_writing_gets_no_card_achievements(
    social_uow, qm_uow, golf_course_uow, user_uow
):
    """El punto gemelo del publicador de resultados: la papelera, en la partida bloqueada."""
    import copy

    ana = await _create_user(user_uow)
    bea = await _create_user(user_uow)
    course = await _create_course(golf_course_uow, ana.id)
    tarjeta = dict.fromkeys(range(1, 19), PAR)
    tarjeta[1] = PAR - 1
    match = await _played_match(
        qm_uow,
        course,
        ana,
        scores_by_hole=tarjeta,
        others=[QuickMatchParticipant.for_user(bea.id)],
    )
    guardada = await qm_uow.quick_matches.find_by_id(match.id)
    guardada.reopen(guardada.finished_at)
    guardada.complete()

    async def _tirada_por_bea(_quick_match_id):
        otra = copy.deepcopy(guardada)
        otra.hide_for(otra.participants[1].participant_id)
        return otra

    qm_uow.quick_matches.find_by_id_for_update = _tirada_por_bea

    await _use_case(social_uow, qm_uow, golf_course_uow, user_uow).execute(str(match.id.value))

    assert ActivityEventType.BIRDIE in {e.type for e in await _feed_de(social_uow, ana)}
    assert ActivityEventType.BIRDIE not in {e.type for e in await _feed_de(social_uow, bea)}
