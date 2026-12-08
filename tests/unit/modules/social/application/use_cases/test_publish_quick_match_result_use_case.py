"""
Tests de «como acabaste la partida rapida» en Actividad (BE-2, bloque D y los
extras del formato: 29, 30 y 31).

Lo ve el jugador y lo ven sus amigos (BOTH), tambien cuando queda el ultimo.
"""

from datetime import datetime
from uuid import uuid4

import pytest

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
from src.modules.social.application.use_cases.get_friends_feed_use_case import (
    GetFriendsFeedUseCase,
)
from src.modules.social.application.use_cases.publish_quick_match_result_use_case import (
    PublishQuickMatchResultUseCase,
)
from src.modules.social.application.use_cases.set_activity_sharing_use_case import (
    SetActivitySharingUseCase,
)
from src.modules.social.domain.entities.friendship import Friendship
from src.modules.social.domain.repositories.activity_event_repository_interface import (
    ActivitySlice,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.social.domain.value_objects.friendship_id import FriendshipId
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as InMemoryUserUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.country_code import CountryCode
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.scoring_format import ScoringFormat

pytestmark = pytest.mark.asyncio

PAR = 4
TODOS_LOS_HOYOS = range(1, 19)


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


@pytest.fixture
def publicar(social_uow, qm_uow, golf_course_uow, user_uow):
    caso = PublishQuickMatchResultUseCase(social_uow, qm_uow, golf_course_uow, user_uow)

    async def _publicar(match, published_at=None) -> int:
        return await caso.execute(str(match.id.value), published_at=published_at)

    return _publicar


async def _user(user_uow, nombre: str = "Juan", share_activity: bool = True) -> User:
    user = User.create(
        first_name=nombre,
        last_name="Lopez",
        email_str=f"qmres_{uuid4().hex[:8]}@test.com",
        plain_password="SecureP@ssw0rd123",
    )
    if not share_activity:
        user.set_activity_sharing(False)
    async with user_uow:
        await user_uow.users.save(user)
    return user


async def _campo(golf_course_uow, creator_id):
    """Par 72: 18 hoyos de par 4, el indice igual al numero."""
    course = GolfCourse.create(
        name="El Saler",
        country_code=CountryCode("ES"),
        course_type=CourseType.STANDARD_18,
        creator_id=creator_id,
        tees=[
            Tee(
                color=TeeColor.YELLOW,
                gender=Gender.MALE,
                identifier="Yellow",
                course_rating=72.0,
                slope_rating=113,
            )
        ],
        holes=[Hole(number=i, par=PAR, stroke_index=i) for i in TODOS_LOS_HOYOS],
    )
    course.approve()
    async with golf_course_uow:
        await golf_course_uow.golf_courses.save(course)
    return course


async def _partida(
    qm_uow,
    course,
    creador: User,
    tarjetas: list[dict[int, int | None]],
    otros=(),
    scoring_format: ScoringFormat | None = ScoringFormat.STABLEFORD,
    match_format: MatchFormat | None = None,
    complete: bool = True,
    congelar: dict | None = None,
):
    """
    Una partida rapida terminada; `tarjetas[i]` es la del participante i.
    `congelar`, el hándicap de perfil de cada uno al empezar (BE #514).
    """
    match = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creador.id,
        golf_course_id=course.id,
        scoring_format=scoring_format,
        match_format=match_format,
    )
    for participante in otros:
        match.add_participant(participante)
    anotador = match.participants[0].participant_id
    match.start(scorer_ids=[anotador])
    if congelar is not None:
        match.freeze_handicaps(congelar)
    if complete:
        match.complete()

    async with qm_uow:
        await qm_uow.quick_matches.add(match)
        for participante, tarjeta in zip(match.participants, tarjetas, strict=False):
            for hoyo, golpes in tarjeta.items():
                await qm_uow.quick_match_hole_scores.add(
                    QuickMatchHoleScore(
                        id=QuickMatchHoleScoreId.generate(),
                        quick_match_id=match.id,
                        hole_number=hoyo,
                        participant_id=participante.participant_id,
                        score=golpes,
                        recorded_by_participant_id=anotador,
                    )
                )
        await qm_uow.commit()
    return match


def _tarjeta(golpes: int, **excepciones: int) -> dict[int, int | None]:
    """Los 18 hoyos con `golpes`, salvo `h3=5` y similares."""
    tarjeta: dict[int, int | None] = dict.fromkeys(TODOS_LOS_HOYOS, golpes)
    for clave, valor in excepciones.items():
        tarjeta[int(clave[1:])] = valor
    return tarjeta


async def _de(social_uow, user: User):
    async with social_uow:
        eventos = await social_uow.activity_events.find_in(
            [ActivitySlice(user_ids=(user.id,), types=frozenset(ActivityEventType))], limit=50
        )
    return [e for e in eventos if e.type == ActivityEventType.QUICK_MATCH_FINISHED]


async def _uno_de(social_uow, user: User):
    (evento,) = await _de(social_uow, user)
    return evento


async def _amigos(social_uow, a: User, b: User) -> None:
    friendship = Friendship.create(id=FriendshipId(uuid4()), requester_id=a.id, addressee_id=b.id)
    friendship.accept()
    async with social_uow:
        await social_uow.friendships.add(friendship)


async def _feed(social_uow, user_uow, viewer: User):
    return await GetFriendsFeedUseCase(
        social_uow, user_uow, InMemoryGolfCourseUnitOfWork()
    ).execute(str(viewer.id.value))


class TestLaPartidaBorradaMientrasSePublica:
    async def test_no_se_publica_nada_de_una_partida_que_ya_no_existe(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given una partida terminada, leida para publicar, que su unico jugador
        tira (y borra) antes de que se escriba el resultado
        When llega la escritura
        Then no publica nada: quedaria en Actividad una tarjeta de una partida
        que ya no existe (26 nov 2026). Se vuelve a mirar la partida, con
        bloqueo, dentro de la transaccion que escribe.
        """
        ana = await _user(user_uow, "Ana")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(qm_uow, course, ana, [_tarjeta(4)])

        async def _ya_borrada(_quick_match_id):
            return None

        qm_uow.quick_matches.find_by_id_for_update = _ya_borrada

        assert await publicar(match) == 0
        assert await _de(social_uow, ana) == []

    @pytest.mark.parametrize("terminada_otra_vez", [False, True])
    async def test_p1_p2_nada_de_una_partida_reabierta_mientras_tanto(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow, terminada_otra_vez
    ):
        """
        Given una partida leida terminada, que su creador reabre (y quiza termina otra
              vez) antes de escribir el resultado
        When llega la escritura
        Then no publica nada: el fin leido ya no es el suyo (API #146)
        """
        import copy
        from datetime import timedelta

        ana = await _user(user_uow, "Ana")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(qm_uow, course, ana, [_tarjeta(4)])
        leida = await qm_uow.quick_matches.find_by_id(match.id)

        async def _reabierta(_quick_match_id):
            otra = copy.deepcopy(leida)
            otra.reopen(otra.finished_at + timedelta(hours=1))
            if terminada_otra_vez:
                otra.complete(otra.reopened_at + timedelta(hours=1))
            return otra

        qm_uow.quick_matches.find_by_id_for_update = _reabierta

        assert await publicar(match) == 0
        assert await _de(social_uow, ana) == []


class TestLaPapelera:
    async def test_nada_para_quien_la_tiene_en_su_papelera(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given un Stableford de Ana y Eva que Eva tiró a su papelera (reabierto y vuelto a
              terminar por Ana)
        When se publica cómo acabó
        Then solo el de Ana; Eva cuenta en la clasificación pero no recibe nada
             (revisión API #146: su aviso abriría una partida que para ella no existe)
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4), _tarjeta(5)],
            otros=[QuickMatchParticipant.for_user(eva.id)],
        )
        guardada = await qm_uow.quick_matches.find_by_id(match.id)
        guardada.hide_for(guardada.participants[1].participant_id)
        # Se tiró terminada; el creador la reabrió y la volvió a terminar
        guardada.reopen(guardada.finished_at)
        guardada.complete()

        assert await publicar(match) == 1
        (de_ana,) = await _de(social_uow, ana)
        assert de_ana.payload["total_players"] == 2
        assert await _de(social_uow, eva) == []

    async def test_quien_la_tira_entre_leer_y_escribir_tampoco_recibe(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        CodeRabbit: una reabierta y vuelta a terminar que Eva tira entre la lectura y la
        escritura: se mira la papelera en la partida BLOQUEADA. El total no cambia.
        """
        import copy

        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4), _tarjeta(5)],
            otros=[QuickMatchParticipant.for_user(eva.id)],
        )
        guardada = await qm_uow.quick_matches.find_by_id(match.id)
        guardada.reopen(guardada.finished_at)
        guardada.complete()

        async def _tirada_por_eva(_quick_match_id):
            otra = copy.deepcopy(guardada)
            otra.hide_for(otra.participants[1].participant_id)
            return otra

        qm_uow.quick_matches.find_by_id_for_update = _tirada_por_eva

        assert await publicar(match) == 1
        (de_ana,) = await _de(social_uow, ana)
        assert de_ana.payload["total_players"] == 2
        assert await _de(social_uow, eva) == []

    async def test_la_primera_publicacion_es_como_siempre(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Nunca reabierta (la primera publicación, o una republicación al fusionar campos):
        como hasta ahora, se publica también para quien la tiró y la papelera lo esconde.
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4), _tarjeta(5)],
            otros=[QuickMatchParticipant.for_user(eva.id)],
        )
        guardada = await qm_uow.quick_matches.find_by_id(match.id)
        guardada.hide_for(guardada.participants[1].participant_id)

        assert await publicar(match) == 2
        assert len(await _de(social_uow, eva)) == 1


class TestStableford:
    async def test_d16_cada_uno_su_puesto_y_sus_puntos_tambien_el_ultimo(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        D16. Given un Stableford de tres a scratch / When se publica / Then cada
        uno su puesto de 3, sus puntos y sus golpes; tambien el ultimo.
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        luz = await _user(user_uow, "Luz")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4), _tarjeta(5), _tarjeta(4, h1=5)],
            otros=[QuickMatchParticipant.for_user(eva.id), QuickMatchParticipant.for_user(luz.id)],
        )

        assert await publicar(match) == 3

        de_ana = await _uno_de(social_uow, ana)
        assert de_ana.source_match_id == str(match.id.value)
        assert de_ana.payload["position"] == 1
        assert de_ana.payload["tied"] is False
        assert de_ana.payload["total_players"] == 3
        assert de_ana.payload["points"] == 36
        assert de_ana.payload["gross_strokes"] == 72
        assert de_ana.payload["scoring_format"] == "STABLEFORD"
        assert de_ana.payload["golf_course_id"] == str(course.id.value)
        assert de_ana.payload["best_gross_in_group"] is False
        de_luz = await _uno_de(social_uow, luz)
        assert (de_luz.payload["position"], de_luz.payload["points"]) == (2, 35)
        de_eva = await _uno_de(social_uow, eva)
        assert (de_eva.payload["position"], de_eva.payload["points"]) == (3, 18)
        assert de_eva.payload["gross_strokes"] == 90

    async def test_d16_tus_amigos_lo_ven(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """D16. Given mi partida publicada / When mi amigo y yo pedimos el feed / Then los dos."""
        yo = await _user(user_uow)
        amigo = await _user(user_uow)
        await _amigos(social_uow, yo, amigo)
        course = await _campo(golf_course_uow, yo.id)
        match = await _partida(qm_uow, course, yo, [_tarjeta(4)])

        await publicar(match)

        tipo = ActivityEventType.QUICK_MATCH_FINISHED.value
        assert [e.type for e in (await _feed(social_uow, user_uow, amigo)).events] == [tipo]
        assert [e.type for e in (await _feed(social_uow, user_uow, yo)).events] == [tipo]

    async def test_d17_empate_a_puntos_mismo_puesto(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        D17 y 31. Given dos con 36 puntos y distintos golpes / When se publica /
        Then los dos 1.º empatados, y el tercero 3.º: no desempatan los golpes.
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        luz = await _user(user_uow, "Luz")
        course = await _campo(golf_course_uow, ana.id)
        # Eva: dos birdies (+2 puntos) y un triple bogey (-2): 36 con 73 golpes
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4), _tarjeta(4, h1=3, h2=3, h3=7), _tarjeta(5)],
            otros=[QuickMatchParticipant.for_user(eva.id), QuickMatchParticipant.for_user(luz.id)],
        )

        await publicar(match)

        de_ana = await _uno_de(social_uow, ana)
        de_eva = await _uno_de(social_uow, eva)
        assert de_ana.payload["points"] == de_eva.payload["points"] == 36
        assert de_eva.payload["gross_strokes"] == 73
        assert (de_ana.payload["position"], de_ana.payload["tied"]) == (1, True)
        assert (de_eva.payload["position"], de_eva.payload["tied"]) == (1, True)
        de_luz = await _uno_de(social_uow, luz)
        assert (de_luz.payload["position"], de_luz.payload["tied"]) == (3, False)

    async def test_d18_jugando_solo_hay_puntos_sin_puesto(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """D18. Given una partida de uno / When se publica / Then sus puntos, sin puesto."""
        yo = await _user(user_uow)
        course = await _campo(golf_course_uow, yo.id)
        match = await _partida(qm_uow, course, yo, [_tarjeta(4)])

        await publicar(match)

        evento = await _uno_de(social_uow, yo)
        assert evento.payload["points"] == 36
        assert evento.payload["position"] is None
        assert evento.payload["total_players"] == 1
        assert evento.payload["best_gross_in_group"] is False

    async def test_30_mejor_bruto_del_grupo_si_no_quedo_primero(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        30. Given Eva con 36 de hándicap gana a puntos y Ana hace menos golpes /
        When se publica / Then Ana 2.ª con la etiqueta de mejor bruto; Eva sin ella.
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4, h1=5), _tarjeta(5)],
            otros=[QuickMatchParticipant.for_user(eva.id).with_handicap(36)],
        )

        await publicar(match)

        de_ana = await _uno_de(social_uow, ana)
        de_eva = await _uno_de(social_uow, eva)
        assert de_eva.payload["position"] == 1
        assert de_ana.payload["position"] == 2
        assert de_ana.payload["gross_strokes"] == 73
        assert de_ana.payload["best_gross_in_group"] is True
        assert de_eva.payload["best_gross_in_group"] is False

    async def test_6_el_mejor_bruto_solo_entre_tarjetas_completas(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        6. Given Eva con 9 hoyos (36 golpes) y Ana con la vuelta entera en 73 /
        When se publica / Then el mejor bruto es Ana: una tarjeta a medias no
        compite en golpes.
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        luz = await _user(user_uow, "Luz")
        pablo = await _user(user_uow, "Pablo")
        course = await _campo(golf_course_uow, ana.id)
        # Pablo: nueve hoyos que suman 73, lo mismo que la vuelta de Ana
        nueve_en_73 = {**dict.fromkeys(range(1, 9), 8), 9: 9}
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4, h1=5), dict.fromkeys(range(1, 10), 4), _tarjeta(5), nueve_en_73],
            otros=[
                QuickMatchParticipant.for_user(eva.id),
                QuickMatchParticipant.for_user(luz.id).with_handicap(36),
                QuickMatchParticipant.for_user(pablo.id),
            ],
        )

        await publicar(match)

        de_ana = await _uno_de(social_uow, ana)
        de_eva = await _uno_de(social_uow, eva)
        de_luz = await _uno_de(social_uow, luz)
        assert (de_luz.payload["position"], de_ana.payload["position"]) == (1, 2)
        assert de_eva.payload["gross_strokes"] == 36
        assert de_ana.payload["best_gross_in_group"] is True
        assert de_eva.payload["best_gross_in_group"] is False
        assert de_luz.payload["best_gross_in_group"] is False
        de_pablo = await _uno_de(social_uow, pablo)
        assert de_pablo.payload["gross_strokes"] == 73
        assert de_pablo.payload["best_gross_in_group"] is False


class TestMedal:
    async def test_29_medal_lleva_neto_y_bruto(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        29. Given un Medal a scratch / When se publica / Then el neto, el bruto
        y el resultado contra el par; y gana quien menos golpes hace.
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4, h1=5), _tarjeta(4, h1=3)],
            otros=[QuickMatchParticipant.for_user(eva.id)],
            scoring_format=ScoringFormat.MEDAL,
        )

        await publicar(match)

        de_ana = await _uno_de(social_uow, ana)
        de_eva = await _uno_de(social_uow, eva)
        assert de_ana.payload["scoring_format"] == "MEDAL"
        assert de_ana.payload["net_strokes"] == 73
        assert de_ana.payload["gross_strokes"] == 73
        assert de_ana.payload["to_par"] == 1
        assert "points" not in de_ana.payload
        assert (de_eva.payload["position"], de_ana.payload["position"]) == (1, 2)
        assert de_eva.payload["to_par"] == -1

    async def test_29_el_neto_descuenta_los_golpes_recibidos(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """29. Given un Medal con 36 de hándicap / When se publica / Then neto menor que bruto."""
        yo = await _user(user_uow)
        yo.update_handicap(36)
        async with user_uow:
            await user_uow.users.save(yo)
        course = await _campo(golf_course_uow, yo.id)
        match = await _partida(
            qm_uow,
            course,
            yo,
            [_tarjeta(5), _tarjeta(5)],
            otros=[QuickMatchParticipant.for_guest("Seve", "Ballesteros", handicap=0)],
            scoring_format=ScoringFormat.MEDAL,
        )

        await publicar(match)

        evento = await _uno_de(social_uow, yo)
        assert evento.payload["gross_strokes"] == 90
        assert evento.payload["net_strokes"] < 90
        assert evento.payload["to_par"] == evento.payload["net_strokes"] - 72
        assert evento.payload["position"] == 1

    async def test_la_raya_suma_su_doble_bogey_neto_al_bruto(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given un Medal con 36 de hándicap y el 1 (índice 1, 2 golpes) recogido
        When se publica
        Then la raya suma `par + 2 + 2` al bruto y `par + 2` al neto

        «Siempre una raya es par + golpes recibidos + 2» (Agustin, 23 oct 2026).
        """
        yo = await _user(user_uow)
        yo.update_handicap(36)
        async with user_uow:
            await user_uow.users.save(yo)
        course = await _campo(golf_course_uow, yo.id)
        match = await _partida(
            qm_uow,
            course,
            yo,
            [_tarjeta(5, h1=None), _tarjeta(5)],
            otros=[QuickMatchParticipant.for_guest("Seve", "Ballesteros", handicap=0)],
            scoring_format=ScoringFormat.MEDAL,
        )

        await publicar(match)

        evento = await _uno_de(social_uow, yo)
        assert evento.payload["gross_strokes"] == 17 * 5 + 8
        # El 95 % de Medal le deja 34: 2 golpes en los índices 1-16 y 1 en el
        # 17 y el 18
        assert evento.payload["net_strokes"] == 15 * 3 + 2 * 4 + 6

    async def test_31_empate_en_medal(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """31. Given dos Medal con el mismo neto / When se publica / Then 1.º empatados."""
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4), _tarjeta(4, h1=5, h2=3)],
            otros=[QuickMatchParticipant.for_user(eva.id)],
            scoring_format=ScoringFormat.MEDAL,
        )

        await publicar(match)

        for user in (ana, eva):
            evento = await _uno_de(social_uow, user)
            assert (evento.payload["position"], evento.payload["tied"]) == (1, True)


class TestMatchPlay:
    async def test_d19_match_play_ganaste_3_y_2(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        D19. Given un individual que Ana gana 3&2 / When se publica / Then Ana
        WON 3&2 contra Eva, Eva LOST, y el amigo de Ana lo ve.
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        amigo = await _user(user_uow, "Amigo")
        await _amigos(social_uow, ana, amigo)
        course = await _campo(golf_course_uow, ana.id)
        dieciseis = dict.fromkeys(range(1, 17), 4)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [{**dieciseis, 1: 3, 2: 3, 3: 3}, dieciseis],
            otros=[QuickMatchParticipant.for_user(eva.id)],
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
        )

        await publicar(match)

        de_ana = await _uno_de(social_uow, ana)
        de_eva = await _uno_de(social_uow, eva)
        assert (de_ana.payload["outcome"], de_ana.payload["score"]) == ("WON", "3&2")
        assert (de_eva.payload["outcome"], de_eva.payload["score"]) == ("LOST", "3&2")
        assert de_ana.payload["match_format"] == "SINGLES"
        assert de_ana.payload["opponents"] == [{"user_id": str(eva.id.value), "name": None}]
        assert "position" not in de_ana.payload
        feed = (await _feed(social_uow, user_uow, amigo)).events
        assert [e.payload["outcome"] for e in feed] == ["WON"]

    async def test_d20_el_invitado_no_tiene_aviso_y_sale_por_su_nombre(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        D20. Given un individual contra un invitado / When se publica / Then un
        aviso, el mio, con el invitado por el nombre de la partida.
        """
        yo = await _user(user_uow)
        course = await _campo(golf_course_uow, yo.id)
        dieciocho = _tarjeta(4)
        match = await _partida(
            qm_uow,
            course,
            yo,
            [dieciocho, dieciocho],
            otros=[QuickMatchParticipant.for_guest("Seve", "Ballesteros")],
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
        )

        assert await publicar(match) == 1

        evento = await _uno_de(social_uow, yo)
        assert (evento.payload["outcome"], evento.payload["score"]) == ("HALVED", "AS")
        assert evento.payload["opponents"] == [{"user_id": None, "name": "Seve Ballesteros"}]

    async def test_d20_el_invitado_cuenta_en_la_clasificacion(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """D20. Given un Stableford con un invitado que gana / When se publica / Then soy 2.º de 2."""
        yo = await _user(user_uow)
        course = await _campo(golf_course_uow, yo.id)
        match = await _partida(
            qm_uow,
            course,
            yo,
            [_tarjeta(5), _tarjeta(4)],
            otros=[QuickMatchParticipant.for_guest("Seve", "Ballesteros")],
        )

        assert await publicar(match) == 1

        evento = await _uno_de(social_uow, yo)
        assert (evento.payload["position"], evento.payload["total_players"]) == (2, 2)


class TestRobustez:
    async def test_d21_con_la_publicacion_apagada_lo_ves_tu_y_no_tus_amigos(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        D21. Given la publicacion apagada / When se publica y luego la enciendo /
        Then yo lo veo; mi amigo no, ni entonces ni despues.
        """
        yo = await _user(user_uow, share_activity=False)
        amigo = await _user(user_uow)
        await _amigos(social_uow, yo, amigo)
        course = await _campo(golf_course_uow, yo.id)
        match = await _partida(qm_uow, course, yo, [_tarjeta(4)])

        await publicar(match)
        assert len((await _feed(social_uow, user_uow, yo)).events) == 1
        assert (await _feed(social_uow, user_uow, amigo)).events == []

        await SetActivitySharingUseCase(user_uow, social_uow).execute(
            str(yo.id.value), enabled=True
        )
        assert (await _feed(social_uow, user_uow, amigo)).events == []

    async def test_publicar_dos_veces_no_duplica(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        yo = await _user(user_uow)
        course = await _campo(golf_course_uow, yo.id)
        match = await _partida(qm_uow, course, yo, [_tarjeta(4)])

        await publicar(match)
        await publicar(match)

        assert len(await _de(social_uow, yo)) == 1

    async def test_una_partida_sin_terminar_no_se_publica(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        yo = await _user(user_uow)
        course = await _campo(golf_course_uow, yo.id)
        match = await _partida(qm_uow, course, yo, [_tarjeta(4)], complete=False)

        assert await publicar(match) == 0

    async def test_quien_no_anoto_nada_no_tiene_aviso_ni_cuenta(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """Given un jugador sin ningun hoyo / When se publica / Then sin aviso y fuera del total."""
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow, course, ana, [_tarjeta(4), {}], otros=[QuickMatchParticipant.for_user(eva.id)]
        )

        assert await publicar(match) == 1

        evento = await _uno_de(social_uow, ana)
        assert evento.payload["total_players"] == 1
        assert evento.payload["position"] is None
        assert await _de(social_uow, eva) == []


# === Tabla del 22 oct 2026, A y D: cuando cuenta una partida rapida ===

IDA = range(1, 10)
VUELTA = range(10, 19)


def _hoyos(hoyos, golpes: int = 4, **excepciones: int) -> dict[int, int | None]:
    """Solo esos hoyos con `golpes`, salvo `h3=5` y similares."""
    tarjeta: dict[int, int | None] = dict.fromkeys(hoyos, golpes)
    for clave, valor in excepciones.items():
        tarjeta[int(clave[1:])] = valor
    return tarjeta


class TestTablaACuandoCuentaElStrokePlay:
    async def test_a2_nueve_hoyos_exactos_cuentan_con_su_puesto(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        A2 y A7. Given dos con los mismos 9 hoyos / When se publica / Then
        puesto de 2, los 9 hoyos en el payload y sin «sin terminar».
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_hoyos(IDA), _hoyos(IDA, 5)],
            otros=[QuickMatchParticipant.for_user(eva.id)],
        )

        await publicar(match)

        de_ana = await _uno_de(social_uow, ana)
        de_eva = await _uno_de(social_uow, eva)
        assert (de_ana.payload["position"], de_ana.payload["total_players"]) == (1, 2)
        assert (de_eva.payload["position"], de_eva.payload["total_players"]) == (2, 2)
        assert de_ana.payload["holes_played"] == 9
        assert de_ana.payload["unfinished"] is False
        assert de_eva.payload["unfinished"] is False

    async def test_a3_a5_con_menos_hoyos_sin_terminar_y_el_otro_como_solo(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        A3 y A5. Given Ana con 9 y Eva con 8 (y mejores numeros) / When se
        publica / Then Eva sin terminar, sin puesto; Ana como quien juega solo:
        sus puntos, sin puesto ni mejor bruto.
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_hoyos(IDA, 5), _hoyos(range(1, 9), 3)],
            otros=[QuickMatchParticipant.for_user(eva.id)],
        )

        await publicar(match)

        de_ana = await _uno_de(social_uow, ana)
        de_eva = await _uno_de(social_uow, eva)
        assert de_ana.payload["unfinished"] is False
        assert de_ana.payload["position"] is None
        assert de_ana.payload["total_players"] == 1
        assert de_ana.payload["points"] == 9
        assert de_ana.payload["best_gross_in_group"] is False
        assert de_eva.payload["unfinished"] is True
        assert de_eva.payload["position"] is None
        assert de_eva.payload["tied"] is False
        assert de_eva.payload["best_gross_in_group"] is False
        assert de_eva.payload["holes_played"] == 8

    async def test_a4_con_ocho_de_referencia_nadie_cuenta(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """A4. Given los dos con 8 hoyos / When se publica / Then los dos sin terminar."""
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        ocho = range(1, 9)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_hoyos(ocho), _hoyos(ocho, 5)],
            otros=[QuickMatchParticipant.for_user(eva.id)],
        )

        await publicar(match)

        for user in (ana, eva):
            evento = await _uno_de(social_uow, user)
            assert evento.payload["unfinished"] is True
            assert evento.payload["position"] is None
            assert evento.payload["total_players"] == 0

    async def test_a4_jugando_solo_menos_de_nueve_hoyos_sin_terminar(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        yo = await _user(user_uow)
        course = await _campo(golf_course_uow, yo.id)
        match = await _partida(qm_uow, course, yo, [_hoyos(range(1, 6))])

        await publicar(match)

        evento = await _uno_de(social_uow, yo)
        assert evento.payload["unfinished"] is True
        assert evento.payload["holes_played"] == 5

    async def test_a_jugando_solo_nueve_hoyos_cuenta(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        yo = await _user(user_uow)
        course = await _campo(golf_course_uow, yo.id)
        match = await _partida(qm_uow, course, yo, [_hoyos(VUELTA)])

        await publicar(match)

        evento = await _uno_de(social_uow, yo)
        assert evento.payload["unfinished"] is False
        assert (evento.payload["position"], evento.payload["total_players"]) == (None, 1)

    async def test_a_mismo_numero_de_hoyos_pero_distintos_nadie_cuenta(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """Given Ana la ida y Eva la vuelta / When se publica / Then las dos sin terminar."""
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_hoyos(IDA), _hoyos(VUELTA)],
            otros=[QuickMatchParticipant.for_user(eva.id)],
        )

        await publicar(match)

        for user in (ana, eva):
            assert (await _uno_de(social_uow, user)).payload["unfinished"] is True

    async def test_a7_el_puesto_solo_entre_los_que_cuentan(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        A7. Given Ana y Eva con 18 y Luz con 17 y mas puntos / When se publica /
        Then Eva 2.ª de 2, y Luz sin terminar.
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        luz = await _user(user_uow, "Luz")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4), _tarjeta(5), _hoyos(range(1, 18), 3)],
            otros=[QuickMatchParticipant.for_user(eva.id), QuickMatchParticipant.for_user(luz.id)],
        )

        await publicar(match)

        de_eva = await _uno_de(social_uow, eva)
        assert (de_eva.payload["position"], de_eva.payload["total_players"]) == (2, 2)
        de_luz = await _uno_de(social_uow, luz)
        assert de_luz.payload["unfinished"] is True
        assert de_luz.payload["position"] is None

    async def test_a2_medal_con_nueve_hoyos_aplica_la_parte_del_handicap(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        A2. Given Medal en la ida: Eva hcp 18 a 5 por hoyo, Ana scratch a 4 /
        When se publica / Then Eva recibe 9 golpes (uno por hoyo jugado) y
        empatan a 36 netos. Ana no tiene hándicap: cuenta como 0 y desempata
        delante de los 18 de Eva (H4, 22 oct 2026).
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_hoyos(IDA), _hoyos(IDA, 5)],
            otros=[QuickMatchParticipant.for_user(eva.id).with_handicap(18)],
            scoring_format=ScoringFormat.MEDAL,
        )

        await publicar(match)

        de_eva = await _uno_de(social_uow, eva)
        assert de_eva.payload["gross_strokes"] == 45
        assert de_eva.payload["net_strokes"] == 36
        assert _puesto(await _uno_de(social_uow, ana)) == (1, False)
        assert _puesto(de_eva) == (2, False)


class TestTablaDMejorBruto:
    async def test_d_si_empata_con_el_primero_nadie_lo_lleva(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        D. Given Eva gana a puntos con 72 golpes y Ana hace tambien 72 / When se
        publica / Then nadie lleva el mejor bruto.
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        luz = await _user(user_uow, "Luz")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            # Eva y Ana 72 golpes; Eva con hcp 18 gana a puntos; Luz 90
            [_tarjeta(4), _tarjeta(4), _tarjeta(5)],
            otros=[
                QuickMatchParticipant.for_user(eva.id).with_handicap(18),
                QuickMatchParticipant.for_user(luz.id),
            ],
        )

        await publicar(match)

        de_eva = await _uno_de(social_uow, eva)
        de_ana = await _uno_de(social_uow, ana)
        assert de_eva.payload["position"] == 1
        assert de_ana.payload["position"] == 2
        assert de_ana.payload["gross_strokes"] == de_eva.payload["gross_strokes"] == 72
        for user in (ana, eva, luz):
            evento = await _uno_de(social_uow, user)
            assert evento.payload["best_gross_in_group"] is False
            assert evento.payload["best_gross_tied"] is False

    async def test_d_compartido_por_dos_que_no_ganan_lo_llevan_los_dos_empatados(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        D. Given Luz gana a puntos con 90 golpes y Ana y Eva hacen 73 / When se
        publica / Then Ana y Eva llevan el mejor bruto, marcado como empate.
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        luz = await _user(user_uow, "Luz")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4, h1=5), _tarjeta(4, h2=5), _tarjeta(5)],
            otros=[
                QuickMatchParticipant.for_user(eva.id),
                QuickMatchParticipant.for_user(luz.id).with_handicap(36),
            ],
        )

        await publicar(match)

        assert (await _uno_de(social_uow, luz)).payload["position"] == 1
        for user in (ana, eva):
            evento = await _uno_de(social_uow, user)
            assert evento.payload["best_gross_in_group"] is True
            assert evento.payload["best_gross_tied"] is True
        de_luz = await _uno_de(social_uow, luz)
        assert de_luz.payload["best_gross_in_group"] is False
        assert de_luz.payload["best_gross_tied"] is False

    async def test_d_unico_y_no_primero_como_hoy(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4, h1=5), _tarjeta(5)],
            otros=[QuickMatchParticipant.for_user(eva.id).with_handicap(36)],
        )

        await publicar(match)

        de_ana = await _uno_de(social_uow, ana)
        assert de_ana.payload["best_gross_in_group"] is True
        assert de_ana.payload["best_gross_tied"] is False

    async def test_d_quien_no_cuenta_no_compite_por_el_mejor_bruto(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        D. Given Luz gana, Ana 73 golpes con los 18 y Eva 60 golpes en 17 hoyos /
        When se publica / Then el mejor bruto es de Ana: Eva no cuenta.
        """
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        luz = await _user(user_uow, "Luz")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4, h1=5), _hoyos(range(1, 18)), _tarjeta(5)],
            otros=[
                QuickMatchParticipant.for_user(eva.id),
                QuickMatchParticipant.for_user(luz.id).with_handicap(36),
            ],
        )

        await publicar(match)

        de_ana = await _uno_de(social_uow, ana)
        de_eva = await _uno_de(social_uow, eva)
        assert de_eva.payload["gross_strokes"] == 68
        assert de_eva.payload["unfinished"] is True
        assert de_eva.payload["best_gross_in_group"] is False
        assert de_ana.payload["best_gross_in_group"] is True
        assert de_ana.payload["best_gross_tied"] is False


class TestTablaACuandoCuentaElMatchPlay:
    async def _singles(self, qm_uow, golf_course_uow, user_uow, tarjetas):
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            tarjetas,
            otros=[QuickMatchParticipant.for_user(eva.id)],
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
        )
        return ana, eva, match

    async def test_a_un_solo_hoyo_ya_no_es_ganaste_1up(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        A. Given un individual con un solo hoyo anotado / When se publica / Then
        los dos sin terminar, sin tanteo.
        """
        ana, eva, match = await self._singles(qm_uow, golf_course_uow, user_uow, [{1: 3}, {1: 4}])

        await publicar(match)

        for user in (ana, eva):
            evento = await _uno_de(social_uow, user)
            assert evento.payload["outcome"] == "UNFINISHED"
            assert evento.payload["unfinished"] is True
            assert evento.payload["score"] is None
            assert evento.payload["holes_played"] == 1

    async def test_a2_nueve_hoyos_y_2up_es_ganada(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ana, eva, match = await self._singles(
            qm_uow, golf_course_uow, user_uow, [_hoyos(IDA, h1=3, h2=3), _hoyos(IDA)]
        )

        await publicar(match)

        de_ana = await _uno_de(social_uow, ana)
        assert (de_ana.payload["outcome"], de_ana.payload["score"]) == ("WON", "2UP")
        assert de_ana.payload["unfinished"] is False
        assert de_ana.payload["holes_played"] == 9
        assert (await _uno_de(social_uow, eva)).payload["outcome"] == "LOST"

    async def test_a_ocho_hoyos_sin_terminar(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ocho = range(1, 9)
        ana, _eva, match = await self._singles(
            qm_uow, golf_course_uow, user_uow, [_hoyos(ocho, h1=3), _hoyos(ocho)]
        )

        await publicar(match)

        assert (await _uno_de(social_uow, ana)).payload["outcome"] == "UNFINISHED"

    async def test_a_un_bando_con_menos_hoyos_sin_terminar(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ana, _eva, match = await self._singles(
            qm_uow, golf_course_uow, user_uow, [_tarjeta(4, h1=3), _hoyos(range(1, 18))]
        )

        await publicar(match)

        assert (await _uno_de(social_uow, ana)).payload["outcome"] == "UNFINISHED"

    async def test_a6_decidido_antes_de_tiempo_cuenta(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """A6. Given 3&2 con un bando que siguio anotando el 17 / When se publica / Then cuenta."""
        dieciseis = dict.fromkeys(range(1, 17), 4)
        ana, _eva, match = await self._singles(
            qm_uow,
            golf_course_uow,
            user_uow,
            [{**dieciseis, 1: 3, 2: 3, 3: 3, 17: 4}, dieciseis],
        )

        await publicar(match)

        de_ana = await _uno_de(social_uow, ana)
        assert (de_ana.payload["outcome"], de_ana.payload["score"]) == ("WON", "3&2")
        assert de_ana.payload["unfinished"] is False

    async def test_a_fourball_el_hoyo_espera_a_las_cuatro_bolas(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        L9 (fourball, Agustin 24 oct, deshace la bola de uno del 22 oct). Given
        la pareja de Ana anota birdie en el 1 y el 2, levanta en el 3 y el 4 y
        no anota mas; Ana y las rivales hacen 4 en los 18 / When se publica /
        Then sin terminar: solo los 4 primeros tienen las cuatro bolas.
        """
        ana = await _user(user_uow, "Ana")
        pepa = await _user(user_uow, "Pepa")
        eva = await _user(user_uow, "Eva")
        luz = await _user(user_uow, "Luz")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4), {1: 3, 2: 3, 3: None, 4: None}, _tarjeta(4), _tarjeta(4)],
            otros=[
                QuickMatchParticipant.for_user(pepa.id, team="A"),
                QuickMatchParticipant.for_user(eva.id, team="B"),
                QuickMatchParticipant.for_user(luz.id, team="B"),
            ],
            scoring_format=None,
            match_format=MatchFormat.FOURBALL,
        )

        await publicar(match)

        for user in (ana, pepa, eva):
            evento = await _uno_de(social_uow, user)
            assert evento.payload["outcome"] == "UNFINISHED"
            assert evento.payload["holes_played"] == 4

    async def test_a_fourball_con_un_hueco_en_cada_bando_avisa_sin_terminar(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Revision (24 oct 2026): Ana y Eva anotan los 18, sus parejas nada.
        Ningun hoyo tiene las cuatro bolas, pero hubo partida: aviso sin terminar.
        """
        ana = await _user(user_uow, "Ana")
        pepa = await _user(user_uow, "Pepa")
        eva = await _user(user_uow, "Eva")
        luz = await _user(user_uow, "Luz")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4), {}, _tarjeta(4), {}],
            otros=[
                QuickMatchParticipant.for_user(pepa.id, team="A"),
                QuickMatchParticipant.for_user(eva.id, team="B"),
                QuickMatchParticipant.for_user(luz.id, team="B"),
            ],
            scoring_format=None,
            match_format=MatchFormat.FOURBALL,
        )

        await publicar(match)

        assert (await _uno_de(social_uow, ana)).payload["outcome"] == "UNFINISHED"
        assert (await _uno_de(social_uow, luz)).payload["outcome"] == "UNFINISHED"

    async def test_a_fourball_un_bando_sin_bola_en_un_hoyo_queda_corto(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """Si ninguno de los dos anota un hoyo, el bando no lo entrego: sin terminar."""
        ana = await _user(user_uow, "Ana")
        pepa = await _user(user_uow, "Pepa")
        eva = await _user(user_uow, "Eva")
        luz = await _user(user_uow, "Luz")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_hoyos(range(1, 18)), _hoyos(range(1, 18)), _tarjeta(4), _tarjeta(4)],
            otros=[
                QuickMatchParticipant.for_user(pepa.id, team="A"),
                QuickMatchParticipant.for_user(eva.id, team="B"),
                QuickMatchParticipant.for_user(luz.id, team="B"),
            ],
            scoring_format=None,
            match_format=MatchFormat.FOURBALL,
        )

        await publicar(match)

        assert (await _uno_de(social_uow, ana)).payload["outcome"] == "UNFINISHED"

    async def test_a_fourball_nueve_hoyos_de_los_cuatro_cuenta(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ana = await _user(user_uow, "Ana")
        pepa = await _user(user_uow, "Pepa")
        eva = await _user(user_uow, "Eva")
        luz = await _user(user_uow, "Luz")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_hoyos(IDA, 3), _hoyos(IDA), _hoyos(IDA), _hoyos(IDA)],
            otros=[
                QuickMatchParticipant.for_user(pepa.id, team="A"),
                QuickMatchParticipant.for_user(eva.id, team="B"),
                QuickMatchParticipant.for_user(luz.id, team="B"),
            ],
            scoring_format=None,
            match_format=MatchFormat.FOURBALL,
        )

        await publicar(match)

        de_pepa = await _uno_de(social_uow, pepa)
        assert (de_pepa.payload["outcome"], de_pepa.payload["score"]) == ("WON", "9UP")
        assert (await _uno_de(social_uow, luz)).payload["outcome"] == "LOST"


class TestTablaASinHoyoAdjudicable:
    """Revision: sin ningun hoyo que adjudicar tambien hay aviso, sin terminar."""

    async def _partida_de(self, qm_uow, golf_course_uow, user_uow, tarjetas, formato, equipos):
        jugadores = [await _user(user_uow, f"J{i}") for i in range(len(tarjetas))]
        course = await _campo(golf_course_uow, jugadores[0].id)
        otros = [
            QuickMatchParticipant.for_user(j.id, team=equipo)
            if equipo
            else QuickMatchParticipant.for_user(j.id)
            for j, equipo in zip(jugadores[1:], equipos, strict=True)
        ]
        match = await _partida(
            qm_uow,
            course,
            jugadores[0],
            tarjetas,
            otros=otros,
            scoring_format=None,
            match_format=formato,
        )
        return jugadores, match

    async def test_ida_frente_a_vuelta_sin_terminar(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        (ana, eva), match = await self._partida_de(
            qm_uow,
            golf_course_uow,
            user_uow,
            [_hoyos(IDA), _hoyos(VUELTA)],
            MatchFormat.SINGLES,
            [None],
        )

        assert await publicar(match) == 2

        for user in (ana, eva):
            evento = await _uno_de(social_uow, user)
            assert evento.payload["outcome"] == "UNFINISHED"
            assert evento.payload["score"] is None
            assert evento.payload["unfinished"] is True
            assert evento.payload["holes_played"] == 0

    async def test_el_rival_sin_ningun_hoyo_sin_terminar(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        (ana, eva), match = await self._partida_de(
            qm_uow, golf_course_uow, user_uow, [_tarjeta(4), {}], MatchFormat.SINGLES, [None]
        )

        assert await publicar(match) == 2

        assert (await _uno_de(social_uow, ana)).payload["outcome"] == "UNFINISHED"
        assert (await _uno_de(social_uow, eva)).payload["outcome"] == "UNFINISHED"

    async def test_sin_ningun_hoyo_de_nadie_no_hay_aviso(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        _, match = await self._partida_de(
            qm_uow, golf_course_uow, user_uow, [{}, {}], MatchFormat.SINGLES, [None]
        )

        assert await publicar(match) == 0

    async def test_foursomes_una_bola_por_bando_nueve_hoyos_cuenta(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """La bola del bando la lleva uno de los dos: basta con la suya."""
        (_ana, pepa, _eva, luz), match = await self._partida_de(
            qm_uow,
            golf_course_uow,
            user_uow,
            [_hoyos(IDA, 3), {}, _hoyos(IDA), {}],
            MatchFormat.FOURSOMES,
            ["A", "B", "B"],
        )

        await publicar(match)

        de_pepa = await _uno_de(social_uow, pepa)
        assert (de_pepa.payload["outcome"], de_pepa.payload["score"]) == ("WON", "9UP")
        assert de_pepa.payload["unfinished"] is False
        assert (await _uno_de(social_uow, luz)).payload["outcome"] == "LOST"

    async def test_foursomes_un_bando_con_un_hoyo_menos_sin_terminar(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        (ana, _pepa, _eva, _luz), match = await self._partida_de(
            qm_uow,
            golf_course_uow,
            user_uow,
            [_hoyos(IDA), {}, _hoyos(range(1, 9)), {}],
            MatchFormat.FOURSOMES,
            ["A", "B", "B"],
        )

        await publicar(match)

        assert (await _uno_de(social_uow, ana)).payload["outcome"] == "UNFINISHED"


async def _con_handicap(user_uow, nombre: str, handicap: float | None) -> User:
    user = await _user(user_uow, nombre)
    if handicap is not None:
        user.update_handicap(handicap)
        async with user_uow:
            await user_uow.users.save(user)
    return user


def _puesto(evento) -> tuple:
    return evento.payload["position"], evento.payload["tied"]


class TestDesempatePorHandicap:
    """
    Tabla del 22 oct 2026, H. En el campo de los tests (CR 72, slope 113, par
    72) el hándicap de juego es el 95 % del índice, redondeado: con 19.0
    recibe 18, un golpe por hoyo, y con 5 en todos hace 36 puntos, como quien
    no recibe ninguno con 4. Con 12.4 recibe 12; con 10.5, 10; con 3.0, 3.
    """

    async def test_h1_empate_a_puntos_delante_el_de_menos_handicap(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ana = await _con_handicap(user_uow, "Ana", 19.0)
        eva = await _user(user_uow, "Eva")
        luz = await _user(user_uow, "Luz")
        course = await _campo(golf_course_uow, ana.id)
        # Eva, 12.4: golpe en los hoyos 1-12; 5 ahi y 4 en el resto, 36
        match = await _partida(
            qm_uow,
            course,
            ana,
            [
                _tarjeta(5),
                _tarjeta(4, **{f"h{i}": 5 for i in range(1, 13)}),
                _tarjeta(6),
            ],
            otros=[
                QuickMatchParticipant.for_user(eva.id).with_handicap(12.4),
                QuickMatchParticipant.for_user(luz.id).with_handicap(30.0),
            ],
        )

        await publicar(match)

        de_ana, de_eva = await _uno_de(social_uow, ana), await _uno_de(social_uow, eva)
        assert de_ana.payload["points"] == de_eva.payload["points"] == 36
        assert _puesto(de_eva) == (1, False)
        assert _puesto(de_ana) == (2, False)
        assert _puesto(await _uno_de(social_uow, luz))[0] == 3

    async def test_h3_con_el_mismo_handicap_exacto_comparten_puesto(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ana = await _con_handicap(user_uow, "Ana", 19.0)
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(5), _tarjeta(5)],
            otros=[QuickMatchParticipant.for_user(eva.id).with_handicap(19.0)],
        )

        await publicar(match)

        assert _puesto(await _uno_de(social_uow, ana)) == (1, True)
        assert _puesto(await _uno_de(social_uow, eva)) == (1, True)

    async def test_h4_sin_handicap_cuenta_como_cero_en_el_empate(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        # Ana sin hándicap no recibe golpes: con 4 en todos, 36 como Eva con 18
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4), _tarjeta(5)],
            otros=[QuickMatchParticipant.for_user(eva.id).with_handicap(19.0)],
        )

        await publicar(match)

        de_ana, de_eva = await _uno_de(social_uow, ana), await _uno_de(social_uow, eva)
        assert de_ana.payload["points"] == de_eva.payload["points"] == 36
        # Ana sin hándicap cuenta como 0: delante de los 19.0 de Eva
        assert _puesto(de_ana) == (1, False)
        assert _puesto(de_eva) == (2, False)

    async def test_h2_cuenta_el_handicap_con_el_que_jugo_la_partida(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given Ana empezo con 19.0 fijado y hoy su perfil dice 2.0 / Then desempata
        con 19.0: Eva, con 10.5, delante. Con el de hoy iria ella primera.
        """
        ana = await _con_handicap(user_uow, "Ana", 2.0)
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(5), _tarjeta(4, **{f"h{i}": 5 for i in range(1, 11)})],
            otros=[QuickMatchParticipant.for_user(eva.id).with_handicap(10.5)],
            congelar={ana.id: 19.0},
        )

        await publicar(match)

        de_ana, de_eva = await _uno_de(social_uow, ana), await _uno_de(social_uow, eva)
        assert de_ana.payload["points"] == de_eva.payload["points"] == 36
        assert _puesto(de_eva) == (1, False)
        assert _puesto(de_ana) == (2, False)

    async def test_h1_empate_a_golpes_netos_en_medal(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ana = await _con_handicap(user_uow, "Ana", 19.0)
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        # Las dos, 72 netos: Ana 90 con 18 golpes (19.0); Eva 75 con 3
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(5), _tarjeta(4, h1=5, h2=5, h3=5)],
            otros=[QuickMatchParticipant.for_user(eva.id).with_handicap(3.0)],
            scoring_format=ScoringFormat.MEDAL,
        )

        await publicar(match)

        de_ana, de_eva = await _uno_de(social_uow, ana), await _uno_de(social_uow, eva)
        assert de_ana.payload["to_par"] == de_eva.payload["to_par"] == 0
        assert _puesto(de_eva) == (1, False)
        assert _puesto(de_ana) == (2, False)

    async def test_empate_triple_mezclado_y_uno_que_no_cuenta(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given tres a 36 con 19.0, 12.4 y 19.0, y una con solo 9 hoyos / Then
        12.4 1.ª; las de 19.0, T2; la de 9 hoyos, sin terminar y sin puesto.
        """
        ana = await _con_handicap(user_uow, "Ana", 19.0)
        eva = await _user(user_uow, "Eva")
        luz = await _user(user_uow, "Luz")
        mar = await _user(user_uow, "Mar")
        course = await _campo(golf_course_uow, ana.id)
        nueve = dict.fromkeys(range(1, 10), 3)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [
                _tarjeta(5),
                _tarjeta(4, **{f"h{i}": 5 for i in range(1, 13)}),
                _tarjeta(5),
                nueve,
            ],
            otros=[
                QuickMatchParticipant.for_user(eva.id).with_handicap(12.4),
                QuickMatchParticipant.for_user(luz.id).with_handicap(19.0),
                QuickMatchParticipant.for_user(mar.id).with_handicap(0.0),
            ],
        )

        await publicar(match)

        assert _puesto(await _uno_de(social_uow, eva)) == (1, False)
        assert _puesto(await _uno_de(social_uow, ana)) == (2, True)
        assert _puesto(await _uno_de(social_uow, luz)) == (2, True)
        de_mar = await _uno_de(social_uow, mar)
        assert de_mar.payload["unfinished"] is True
        assert de_mar.payload["position"] is None
        assert de_mar.payload["total_players"] == 3


class TestSinHandicapCuentaComoCero:
    """Agustín, 22 oct 2026: sin hándicap ni uno manual, juega con 0."""

    async def test_match_play_contra_uno_sin_handicap_se_decide(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given Ana con 10 y Eva sin hándicap, Ana a 4 y Eva a 5 / Then Ana gana
        y Eva pierde: lo mismo que dice «Partidas juntos» de esa partida.
        """
        ana = await _con_handicap(user_uow, "Ana", 10.0)
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4), _tarjeta(5)],
            otros=[QuickMatchParticipant.for_user(eva.id)],
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
        )

        await publicar(match)

        assert (await _uno_de(social_uow, ana)).payload["outcome"] == "WON"
        assert (await _uno_de(social_uow, eva)).payload["outcome"] == "LOST"


class TestMatchPlayDecididoAntesDeTiempo:
    """
    Agustín, 22 oct 2026: el aviso de match play que cuenta con menos de 18
    hoyos dice «· N hoyos», salvo que se decidiera antes de tiempo (un 3&2 ya
    lo dice). Para eso el payload lleva `decided_early` junto a `holes_played`.
    """

    async def _singles(self, user_uow, qm_uow, golf_course_uow, tarjetas):
        ana, eva = await _user(user_uow, "Ana"), await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            tarjetas,
            otros=[QuickMatchParticipant.for_user(eva.id)],
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
        )
        return ana, eva, match

    async def test_decidido_antes_de_tiempo(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """Ana gana los 10 primeros y se deja de jugar: 10&8, decidido antes de tiempo."""
        diez = range(1, 11)
        ana, eva, match = await self._singles(
            user_uow,
            qm_uow,
            golf_course_uow,
            [dict.fromkeys(diez, 3), dict.fromkeys(diez, 4)],
        )

        await publicar(match)

        for user in (ana, eva):
            payload = (await _uno_de(social_uow, user)).payload
            assert payload["score"] == "10&8"
            assert payload["decided_early"] is True
            assert payload["unfinished"] is False

    async def test_hasta_el_18_no_se_decidio_antes(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ana, _eva, match = await self._singles(
            user_uow, qm_uow, golf_course_uow, [_tarjeta(4, h1=3), _tarjeta(4)]
        )

        await publicar(match)

        payload = (await _uno_de(social_uow, ana)).payload
        assert (payload["outcome"], payload["score"]) == ("WON", "1UP")
        assert (payload["decided_early"], payload["holes_played"]) == (False, 18)

    async def test_nueve_hoyos_que_cuentan_sin_decidirse_antes(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ida = dict.fromkeys(range(1, 10), 4)
        _ana, eva, match = await self._singles(
            user_uow, qm_uow, golf_course_uow, [{**ida, 1: 3}, ida]
        )

        await publicar(match)

        payload = (await _uno_de(social_uow, eva)).payload
        assert payload["outcome"] == "LOST"
        assert (payload["decided_early"], payload["holes_played"]) == (False, 9)

    async def test_sin_terminar_tambien_lleva_el_campo(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ana, _eva, match = await self._singles(user_uow, qm_uow, golf_course_uow, [{1: 3}, {1: 4}])

        await publicar(match)

        payload = (await _uno_de(social_uow, ana)).payload
        assert payload["unfinished"] is True
        assert payload["decided_early"] is False


class TestLaFechaDeLaPartida:
    """L5 y L7 (Agustin, 24 oct 2026)."""

    async def test_l7_se_jugo_cuando_empezo_y_no_cuando_se_creo(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ana = await _user(user_uow, "Ana")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(qm_uow, course, ana, [_tarjeta(4)])
        match._created_at = datetime(2026, 10, 16, 18, 0)
        match._started_at = datetime(2026, 10, 18, 7, 0)

        await publicar(match)

        assert (await _uno_de(social_uow, ana)).occurred_at == datetime(2026, 10, 18, 7, 0)

    async def test_l5_con_su_fecha_de_publicacion_sale_en_ese_dia(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ana = await _user(user_uow, "Ana")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(qm_uow, course, ana, [_tarjeta(4)])

        await publicar(match, published_at=datetime(2026, 10, 18, 7, 0))

        assert (await _uno_de(social_uow, ana)).published_at == datetime(2026, 10, 18, 7, 0)

    async def test_l6_sin_ella_sale_ahora(
        self, publicar, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        ana = await _user(user_uow, "Ana")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(qm_uow, course, ana, [_tarjeta(4)])
        antes = ahora_utc_sin_zona()

        await publicar(match)

        assert (await _uno_de(social_uow, ana)).published_at >= antes


class TestQuienTerminaLaPartida:
    async def test_the_finisher_gets_only_the_badge_and_the_others_the_alert(
        self, social_uow, qm_uow, golf_course_uow, user_uow
    ):
        """
        Given: Una partida de Ana y Eva que Ana termina («Terminar», ADR-063)
        When: Se publica su resultado diciendo quién la terminó
        Then: Ana recibe solo el número; Eva, la alerta de cómo acabó
        """
        from src.modules.user.domain.value_objects.aviso_push import PushKind

        class Buzon:
            def __init__(self):
                self.avisos = []

            async def encola(self, avisos):
                self.avisos.extend(avisos)

            async def traslada_origenes(self, de_a):
                return None

        ana = await _user(user_uow, "Ana")
        eva = await _user(user_uow, "Eva")
        course = await _campo(golf_course_uow, ana.id)
        match = await _partida(
            qm_uow,
            course,
            ana,
            [_tarjeta(4), _tarjeta(5)],
            otros=[QuickMatchParticipant.for_user(eva.id)],
        )
        buzon = Buzon()
        caso = PublishQuickMatchResultUseCase(
            social_uow, qm_uow, golf_course_uow, user_uow, buzon=buzon
        )

        await caso.execute(str(match.id.value), finished_by=ana.id)

        assert {(a.user_id, a.kind) for a in buzon.avisos} == {
            (ana.id, PushKind.BADGE),
            (eva.id, PushKind.ALERT),
        }
