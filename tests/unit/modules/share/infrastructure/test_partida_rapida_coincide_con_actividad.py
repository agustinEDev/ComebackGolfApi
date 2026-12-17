"""
La clasificación y el match play de una partida rápida terminada que se comparten son los
que se publican en Actividad: el mismo cálculo (ADR-068, revisión de API-2, punto 5).

Con las partidas, los usuarios y el campo en memoria, la vista de verdad de quick_match y el
caso de uso de Actividad de verdad.

| Caso | Situación                                            | Resultado                           |
|------|------------------------------------------------------|-------------------------------------|
| C1   | Empate a puntos: deshace el índice con el que jugó   | Puestos iguales que en Actividad    |
| C2   | Uno solo con los hoyos de la referencia              | Sin puesto, como en Actividad       |
| C3   | Medal                                                | Por neto al par, como en Actividad  |
| C4   | Match play decidido antes del 18                     | «3&2», como en Actividad            |
| C5   | Match play que no cuenta (hoyos distintos)           | NO_RESULT                           |
| C6   | Terminada sin nadie a nueve hoyos                    | NO_SCORES                           |
| C7   | Quien ni juega ni es amigo                           | ShareTargetNotFoundError            |
| C8   | Un amigo: el invitado y el bloqueado                 | «Jugador», sin HCP ni cuenta        |
| C9   | Un amigo: la tarjeta de quien no puede ver           | ShareTargetNotFoundError            |
| C10  | Foursomes con los bandos cruzados (A, B, A, B)       | Bola de la pareja; bandos en orden  |
"""

from uuid import uuid4

import pytest

from src.modules.quick_match.application.use_cases.get_shared_quick_match_use_case import (
    GetSharedQuickMatchUseCase,
)
from src.modules.quick_match.domain.services.scoring_coverage_service import (
    ScoringCoverageService,
)
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.share.application.exceptions import (
    MotivoNoDisponible,
    ShareNotAvailableError,
    ShareTargetNotFoundError,
)
from src.modules.share.domain.value_objects.instantanea import PartidoRyder
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
from src.modules.share.infrastructure.adapters.partida_rapida_adapter import (
    ComoAcaboLaPartidaRapida,
    LectorDePartidaRapidaAdapter,
)
from src.modules.social.domain.entities.friendship import Friendship
from src.modules.social.domain.value_objects.friendship_id import FriendshipId
from src.shared.domain.services.match_play_scoring import MatchPlayScoring
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.scoring_format import ScoringFormat
from tests.unit.modules.social.application.use_cases.test_publish_quick_match_result_use_case import (
    _amigos,
    _campo,
    _con_handicap,
    _partida,
    _tarjeta,
    _uno_de,
    _user,
    golf_course_uow,
    publicar,
    qm_uow,
    social_uow,
    user_uow,
)

__all__ = ["golf_course_uow", "publicar", "qm_uow", "social_uow", "user_uow"]

pytestmark = pytest.mark.asyncio


@pytest.fixture
def compartir(qm_uow, golf_course_uow, user_uow, social_uow):
    lector = LectorDePartidaRapidaAdapter(
        compartida=GetSharedQuickMatchUseCase(
            qm_uow,
            user_uow,
            social_uow,
            MatchPlayScoring(),
            ScoringCoverageService(),
            golf_course_uow,
        ),
        campos=golf_course_uow,
        como_acabo=ComoAcaboLaPartidaRapida(qm_uow, golf_course_uow, user_uow),
    )

    async def _compartir(match, quien):
        return await lector.lee(
            ShareScope.QUICK_MATCH, match.id.value, quien.id, False, kind=ShareKind.STANDINGS
        )

    return _compartir


async def _puestos_en_actividad(social_uow, usuarios):
    puestos = {}
    for u in usuarios:
        payload = (await _uno_de(social_uow, u)).payload
        puestos[u.id.value] = (payload["position"], payload["tied"])
    return puestos


async def test_c1_tie_on_points_is_broken_by_the_played_index_as_in_activity(
    compartir, publicar, social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: Ana (19,0) y Eva (12,4 fijado al empezar) empatan a 36 puntos; Luz, 30,0, menos
    When: se comparte la clasificación y se publica en Actividad
    Then: Eva 1.ª y Ana 2.ª (menos índice delante) en los dos sitios, Luz 3.ª
    """
    ana = await _con_handicap(user_uow, "Ana", 19.0)
    eva = await _user(user_uow, "Eva")
    luz = await _user(user_uow, "Luz")
    course = await _campo(golf_course_uow, ana.id)
    match = await _partida(
        qm_uow,
        course,
        ana,
        [_tarjeta(5), _tarjeta(4, **{f"h{i}": 5 for i in range(1, 13)}), _tarjeta(6)],
        otros=[
            QuickMatchParticipant.for_user(eva.id).with_handicap(12.4),
            QuickMatchParticipant.for_user(luz.id).with_handicap(30.0),
        ],
    )

    tabla = (await compartir(match, ana)).contenido
    await publicar(match)

    compartidos = {f.user_id: (f.puesto, f.empatado) for f in tabla.filas}
    assert compartidos == await _puestos_en_actividad(social_uow, [ana, eva, luz])
    assert [f.nombre for f in tabla.filas][:2] == ["Eva Lopez", "Ana Lopez"]
    assert tabla.filas[0].valor == tabla.filas[1].valor == 36


async def test_c2_only_one_counting_has_no_position_as_in_activity(
    compartir, publicar, social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: Ana con los 18 hoyos y Eva con 10
    When: se comparte la clasificación y se publica
    Then: nadie tiene puesto (Ana cuenta sola, como quien juega solo), en los dos sitios
    """
    ana = await _user(user_uow, "Ana")
    eva = await _user(user_uow, "Eva")
    course = await _campo(golf_course_uow, ana.id)
    diez = dict.fromkeys(range(1, 11), 4)
    match = await _partida(
        qm_uow,
        course,
        ana,
        [_tarjeta(4), diez],
        otros=[QuickMatchParticipant.for_user(eva.id)],
    )

    tabla = (await compartir(match, ana)).contenido
    await publicar(match)

    assert {f.user_id: (f.puesto, f.empatado) for f in tabla.filas} == (
        await _puestos_en_actividad(social_uow, [ana, eva])
    )
    assert all(f.puesto is None for f in tabla.filas)


async def test_c3_medal_by_net_to_par_as_in_activity(
    compartir, publicar, social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: un Medal: Ana a 5 en todos y Eva a 4
    When: se comparte y se publica
    Then: Eva 1.ª con su neto al par, los mismos puestos que en Actividad
    """
    ana = await _user(user_uow, "Ana")
    eva = await _user(user_uow, "Eva")
    course = await _campo(golf_course_uow, ana.id)
    match = await _partida(
        qm_uow,
        course,
        ana,
        [_tarjeta(5), _tarjeta(4)],
        otros=[QuickMatchParticipant.for_user(eva.id)],
        scoring_format=ScoringFormat.MEDAL,
    )

    tabla = (await compartir(match, ana)).contenido
    await publicar(match)

    assert {f.user_id: (f.puesto, f.empatado) for f in tabla.filas} == (
        await _puestos_en_actividad(social_uow, [ana, eva])
    )
    assert [(f.nombre, f.valor) for f in tabla.filas] == [("Eva Lopez", 0), ("Ana Lopez", 18)]
    assert (await _uno_de(social_uow, eva)).payload["to_par"] == 0


async def test_c4_match_play_decided_before_the_18th_is_3_and_2_as_in_activity(
    compartir, publicar, social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: un individual: Ana gana del 1 al 3 y empatan del 4 al 16 (se decide en el 16)
    When: se comparte y se publica
    Then: «3&2» para Ana (no «3UP»), el mismo tanteo que en Actividad
    """
    ana = await _user(user_uow, "Ana")
    eva = await _user(user_uow, "Eva")
    course = await _campo(golf_course_uow, ana.id)
    hoyos = range(1, 17)
    match = await _partida(
        qm_uow,
        course,
        ana,
        [dict.fromkeys(hoyos, 4), {h: 5 if h <= 3 else 4 for h in hoyos}],
        otros=[QuickMatchParticipant.for_user(eva.id)],
        scoring_format=None,
        match_format=MatchFormat.SINGLES,
    )

    leida = await compartir(match, ana)
    await publicar(match)

    assert leida.contenido == PartidoRyder(
        "SINGLES", "", "", ("Ana Lopez",), ("Eva Lopez",), "3&2", "A", None
    )
    assert (await _uno_de(social_uow, ana)).payload["score"] == "3&2"
    assert leida.player_ids == (ana.id.value, eva.id.value)


async def test_c5_match_play_that_does_not_count_cannot_be_shared(
    compartir, qm_uow, golf_course_uow, user_uow
):
    """
    Given: un individual terminado con 10 hoyos de Ana y 9 de Eva, sin decidir
    When: se comparte
    Then: NO_RESULT (en Actividad sale «sin terminar»)
    """
    ana = await _user(user_uow, "Ana")
    eva = await _user(user_uow, "Eva")
    course = await _campo(golf_course_uow, ana.id)
    match = await _partida(
        qm_uow,
        course,
        ana,
        [dict.fromkeys(range(1, 11), 4), dict.fromkeys(range(1, 10), 4)],
        otros=[QuickMatchParticipant.for_user(eva.id)],
        scoring_format=None,
        match_format=MatchFormat.SINGLES,
    )

    with pytest.raises(ShareNotAvailableError) as error:
        await compartir(match, ana)

    assert error.value.reason is MotivoNoDisponible.NO_RESULT


async def test_c6_finished_without_anyone_at_nine_holes_has_no_scores(
    compartir, qm_uow, golf_course_uow, user_uow
):
    """
    Given: un Stableford terminado con 8 hoyos de Ana y 5 de Eva
    When: se comparte la clasificación
    Then: NO_SCORES: nadie llega a los nueve hoyos
    """
    ana = await _user(user_uow, "Ana")
    eva = await _user(user_uow, "Eva")
    course = await _campo(golf_course_uow, ana.id)
    match = await _partida(
        qm_uow,
        course,
        ana,
        [dict.fromkeys(range(1, 9), 4), dict.fromkeys(range(1, 6), 4)],
        otros=[QuickMatchParticipant.for_user(eva.id)],
    )

    with pytest.raises(ShareNotAvailableError) as error:
        await compartir(match, ana)

    assert error.value.reason is MotivoNoDisponible.NO_SCORES


async def test_c7_outsider_cannot_share_it(compartir, qm_uow, golf_course_uow, user_uow):
    """Given: quien ni juega ni es amigo When: comparte Then: ShareTargetNotFoundError."""
    ana = await _user(user_uow, "Ana")
    otro = await _user(user_uow, "Otro")
    course = await _campo(golf_course_uow, ana.id)
    match = await _partida(qm_uow, course, ana, [_tarjeta(4)])

    with pytest.raises(ShareTargetNotFoundError):
        await compartir(match, otro)


async def _con_un_bloqueado(qm_uow, golf_course_uow, user_uow, social_uow):
    """Ana juega con Rafa (que bloqueó a Eva) y un invitado; Eva es amiga de Ana."""
    ana = await _user(user_uow, "Ana")
    rafa = await _user(user_uow, "Rafa")
    eva = await _user(user_uow, "Eva")
    await _amigos(social_uow, ana, eva)
    async with social_uow:
        await social_uow.friendships.add(
            Friendship.create_blocked(FriendshipId(uuid4()), rafa.id, eva.id)
        )
    course = await _campo(golf_course_uow, ana.id)
    match = await _partida(
        qm_uow,
        course,
        ana,
        [_tarjeta(4), _tarjeta(5), _tarjeta(6)],
        otros=[
            QuickMatchParticipant.for_user(rafa.id),
            QuickMatchParticipant.for_guest("Pepe", "Ruiz", 20.0),
        ],
    )
    return ana, rafa, eva, match


async def test_c8_a_friend_sees_the_guest_and_the_blocked_as_jugador_without_hcp(
    compartir, qm_uow, golf_course_uow, user_uow, social_uow
):
    """
    Given: Eva, amiga de Ana, comparte una partida de Ana con Rafa (bloqueo) y un invitado
    When: se lee la clasificación
    Then: Ana con su nombre; Rafa y el invitado, «Jugador», sin HCP de juego ni cuenta
    """
    ana, _, eva, match = await _con_un_bloqueado(qm_uow, golf_course_uow, user_uow, social_uow)

    tabla = (await compartir(match, eva)).contenido

    filas = [(f.nombre, f.hcp is None, f.user_id) for f in tabla.filas]
    assert filas == [
        ("Ana Lopez", False, ana.id.value),
        ("Jugador", True, None),
        ("Jugador", True, None),
    ]


async def test_c9_a_friend_cannot_share_the_card_of_someone_hidden(
    qm_uow, golf_course_uow, user_uow, social_uow
):
    """
    Given: Eva, amiga de Ana, en la misma partida
    When: comparte la tarjeta de Rafa (bloqueo) o la del invitado
    Then: ShareTargetNotFoundError: no puede ver de quién es
    """
    _, rafa, eva, match = await _con_un_bloqueado(qm_uow, golf_course_uow, user_uow, social_uow)
    lector = LectorDePartidaRapidaAdapter(
        compartida=GetSharedQuickMatchUseCase(
            qm_uow,
            user_uow,
            social_uow,
            MatchPlayScoring(),
            ScoringCoverageService(),
            golf_course_uow,
        ),
        campos=golf_course_uow,
        como_acabo=ComoAcaboLaPartidaRapida(qm_uow, golf_course_uow, user_uow),
    )

    for participante in match.participants[1:]:
        with pytest.raises(ShareTargetNotFoundError):
            await lector.lee(
                ShareScope.QUICK_MATCH,
                match.id.value,
                eva.id,
                False,
                kind=ShareKind.SCORECARD,
                subject_id=participante.participant_id.value,
            )
    assert match.participants[1].user_id == rafa.id


async def test_c10_foursomes_with_interleaved_teams_card_and_result(
    compartir, publicar, social_uow, qm_uow, golf_course_uow, user_uow
):
    """
    Given: un foursomes con los bandos cruzados en el orden guardado (A, B, A, B); cada bando
        anota su bola a nombre de su primer jugador; A gana del 1 al 10 (10&8)
    When: el tercero (del bando A) comparte su tarjeta, y se comparte el resultado
    Then: la tarjeta es la bola de su pareja con los dos nombres y sin puntos; el resultado,
        cada bando en su orden y el tanteo de Actividad
    """
    jugadores = [await _user(user_uow, f"J{i}") for i in range(4)]
    course = await _campo(golf_course_uow, jugadores[0].id)
    otros = [
        QuickMatchParticipant.for_user(j.id, team=equipo)
        for j, equipo in zip(jugadores[1:], ["B", "A", "B"], strict=True)
    ]
    diez = range(1, 11)
    match = await _partida(
        qm_uow,
        course,
        jugadores[0],
        [dict.fromkeys(diez, 4), dict.fromkeys(diez, 5), {}, {}],
        otros=otros,
        scoring_format=None,
        match_format=MatchFormat.FOURSOMES,
    )
    lector = LectorDePartidaRapidaAdapter(
        compartida=GetSharedQuickMatchUseCase(
            qm_uow,
            user_uow,
            social_uow,
            MatchPlayScoring(),
            ScoringCoverageService(),
            golf_course_uow,
        ),
        campos=golf_course_uow,
        como_acabo=ComoAcaboLaPartidaRapida(qm_uow, golf_course_uow, user_uow),
    )

    tarjeta = (
        await lector.lee(
            ShareScope.QUICK_MATCH,
            match.id.value,
            jugadores[2].id,
            False,
            kind=ShareKind.SCORECARD,
            subject_id=match.participants[2].participant_id.value,
        )
    ).contenido
    partido = (await compartir(match, jugadores[2])).contenido
    await publicar(match)

    assert tarjeta.nombres == ("J0 Lopez", "J2 Lopez")
    assert (tarjeta.jugados, tarjeta.con_puntos) == (10, False)
    assert partido.jugadores_a == ("J0 Lopez", "J2 Lopez")
    assert partido.jugadores_b == ("J1 Lopez", "J3 Lopez")
    assert partido.resultado == (await _uno_de(social_uow, jugadores[2])).payload["score"]
    assert partido.resultado == "10&8"
