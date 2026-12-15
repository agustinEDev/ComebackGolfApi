"""
«Confirmar e iniciar» la partida que el asistente guardó sin empezar para los sitios de
WhatsApp (ADR-067, 15 dic 2026): `POST /quick-matches/start` con su mismo id.

| Caso | Situación                                          | Resultado                              |
|------|----------------------------------------------------|----------------------------------------|
| E1   | Pendiente con un sitio confirmado; se inicia con un| En juego: el sitio, el amigo y los     |
|      | amigo y sus anotadores                             | hándicaps fijados; `created`           |
| E2   | Reintento, ya en juego                             | La misma, `created` false              |
| E3   | Con un sitio sin confirmar                         | UnconfirmedSlotViolation; sigue sin    |
|      |                                                    | empezar                                |
| E4   | Pendiente de otro creador con ese id               | QuickMatchIdTakenError                 |
| E5   | Otro nombre en la petición                         | Se ignora: manda el de la guardada     |
| E6   | Un amigo de la petición ya entró por su enlace     | No se vuelve a añadir (sin 409); empieza|
| E8   | Una pendiente de antes (no del asistente) con ese  | La que hay, sin tocarla (`created`     |
|      | id                                                 | false), como antes                     |
| E9   | Una petición nueva choca al guardar con la que     | Sigue el camino de iniciarla: en juego |
|      | guardó el asistente a la vez                       | (`created`)                            |
| E7   | Otro campo, formato, porcentaje, modo o barra del  | 409 PENDING_SETTINGS_CHANGED, y sigue  |
|      | creador                                            | sin empezar                            |
"""

from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.exceptions import QuickMatchIdTakenError
from src.modules.quick_match.application.use_cases.create_and_start_quick_match_use_case import (
    CreateAndStartQuickMatchUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    UnconfirmedSlotViolation,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat
from tests.unit.modules.quick_match.application.use_cases.test_create_and_start_quick_match_use_case import (
    _amigo,
    _jugadores,
    _peticion,
)

pytestmark = pytest.mark.asyncio


async def _pendiente(qm_uow, creator, course, confirmar=True, del_asistente=True):
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creator.id,
        golf_course_id=course.id,
        match_format=MatchFormat.FOURBALL,
        creator_tee_color=TeeColor.WHITE,
        creator_tee_gender=Gender.MALE,
        from_wizard=del_asistente,
    )
    partida.assign_team(partida.creator_participant_id, "A")
    sitio = ParticipantId(uuid4())
    partida.prepare_slot(sitio, team="B")
    if confirmar:
        partida.confirm_slot(sitio, "Juan", None, TeeColor.WHITE, Gender.MALE)
    async with qm_uow:
        await qm_uow.quick_matches.add(partida)
    return partida, sitio


def _caso(qm_uow, golf_course_uow, social_uow, user_uow):
    return CreateAndStartQuickMatchUseCase(qm_uow, golf_course_uow, social_uow, user_uow)


def _empezar(partida, creator, course, friends, **mas):
    mas.setdefault("match_format", "FOURBALL")
    return _peticion(
        creator,
        course,
        friends=[_amigo(f, team=t) for f, t in zip(friends, ("A", "B"), strict=False)],
        quick_match_id=partida.id.value,
        **mas,
    )


async def test_start_pending_completes_roster_and_starts(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    E1. Given la partida del asistente sin empezar, con un sitio de WhatsApp confirmado
    When: se inicia con su id, dos amigos y el creador anotando
    Then: en juego, con el sitio, los amigos y los hándicaps fijados; `created`
    """
    creator, friends, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=2)
    partida, sitio = await _pendiente(qm_uow, creator, course)

    resultado = await _caso(qm_uow, golf_course_uow, social_uow, user_uow).execute(
        _empezar(partida, creator, course, friends)
    )

    assert resultado.created is True
    assert resultado.quick_match.status == "IN_PROGRESS"
    ids = {p.participant_id for p in resultado.quick_match.participants}
    assert sitio.value in ids and {f.id.value for f in friends} <= ids
    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(partida.id)
    assert all(p.handicap_frozen for p in guardada.participants)


async def test_start_pending_retry_same_match_not_created(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    E2. Given la partida del asistente, ya iniciada
    When: se reintenta con el mismo id
    Then: la misma, `created` false
    """
    creator, friends, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=2)
    partida, _ = await _pendiente(qm_uow, creator, course)
    caso = _caso(qm_uow, golf_course_uow, social_uow, user_uow)
    await caso.execute(_empezar(partida, creator, course, friends))

    otra_vez = await caso.execute(_empezar(partida, creator, course, friends))

    assert otra_vez.created is False
    assert otra_vez.quick_match.id == partida.id.value


async def test_start_pending_with_unconfirmed_slot_raises(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    E3. Given la partida del asistente con un sitio sin confirmar
    When: se inicia
    Then: UnconfirmedSlotViolation, y sigue sin empezar
    """
    creator, friends, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=2)
    partida, _ = await _pendiente(qm_uow, creator, course, confirmar=False)

    with pytest.raises(UnconfirmedSlotViolation):
        await _caso(qm_uow, golf_course_uow, social_uow, user_uow).execute(
            _empezar(partida, creator, course, friends)
        )

    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(partida.id)
    assert guardada.status.is_pending()


async def test_start_pending_of_another_creator_raises(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    E4. Given la partida pendiente de Ana
    When: Bea inicia una con ese mismo id
    Then: QuickMatchIdTakenError
    """
    creator, _, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=0)
    otra, friends, _ = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=2)
    partida, _ = await _pendiente(qm_uow, creator, course)

    with pytest.raises(QuickMatchIdTakenError):
        await _caso(qm_uow, golf_course_uow, social_uow, user_uow).execute(
            _empezar(partida, otra, course, friends)
        )


async def test_start_pending_other_name_ignored(qm_uow, golf_course_uow, social_uow, user_uow):
    """
    E5. Given la partida del asistente (fourball, con la barra blanca del creador)
    When: se inicia con otro nombre en la petición
    Then: se ignora: sigue sin nombre, y fourball
    """
    creator, friends, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=2)
    partida, _ = await _pendiente(qm_uow, creator, course)

    resultado = await _caso(qm_uow, golf_course_uow, social_uow, user_uow).execute(
        _empezar(partida, creator, course, friends, name="Otra cosa")
    )

    assert (resultado.quick_match.name, resultado.quick_match.match_format) == (None, "FOURBALL")


async def test_start_pending_friend_already_in_skipped(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    E6. Given la partida del asistente en la que uno de los amigos ya entró por su enlace
        (ocupó el sitio)
    When: se inicia con ese amigo también en la petición
    Then: no se vuelve a añadir (sin 409): empieza, con él una sola vez
    """
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    creator, friends, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=3)
    partida, sitio = await _pendiente(qm_uow, creator, course)
    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(partida.id)
        guardada.claim_slot(sitio, friends[1].id, uuid4(), ahora_utc_sin_zona())
        await qm_uow.quick_matches.update(guardada)

    resultado = await _caso(qm_uow, golf_course_uow, social_uow, user_uow).execute(
        _peticion(
            creator,
            course,
            friends=[
                _amigo(friends[0], team="A"),
                _amigo(friends[1], team="B"),
                _amigo(friends[2], team="B"),
            ],
            quick_match_id=partida.id.value,
            match_format="FOURBALL",
        )
    )

    ids = [p.participant_id for p in resultado.quick_match.participants]
    assert resultado.quick_match.status == "IN_PROGRESS"
    assert ids.count(friends[1].id.value) == 1


@pytest.mark.parametrize(
    "cambio",
    [
        {"golf_course_id": uuid4()},
        {"match_format": "SINGLES"},
        {"allowance_percentage": 80},
        {"play_mode": "SCRATCH"},
        {"creator_tee_color": "YELLOW"},
    ],
)
async def test_start_pending_other_settings_raises(
    qm_uow, golf_course_uow, social_uow, user_uow, cambio
):
    """
    E7. Given la partida del asistente (fourball, en el campo de Ana, barra blanca)
    When: se inicia con otro campo, formato, porcentaje, modo o barra del creador
    Then: 409 PENDING_SETTINGS_CHANGED, y sigue sin empezar
    """
    from src.modules.quick_match.application.exceptions import PendingSettingsChangedError

    creator, friends, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=2)
    partida, _ = await _pendiente(qm_uow, creator, course)

    with pytest.raises(PendingSettingsChangedError):
        await _caso(qm_uow, golf_course_uow, social_uow, user_uow).execute(
            _empezar(partida, creator, course, friends, **cambio)
        )

    async with qm_uow:
        assert (await qm_uow.quick_matches.find_by_id(partida.id)).status.is_pending()


async def test_start_old_pending_returns_it_untouched(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    E8. Given una partida pendiente de antes (no del asistente) con ese id
    When: «Confirmar e iniciar» con su id
    Then: la que hay, sin tocarla (`created` false): como antes de ADR-067
    """
    creator, friends, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=2)
    partida, _ = await _pendiente(qm_uow, creator, course, del_asistente=False)

    resultado = await _caso(qm_uow, golf_course_uow, social_uow, user_uow).execute(
        _empezar(partida, creator, course, friends)
    )

    assert resultado.created is False
    assert resultado.quick_match.status == "PENDING"


async def test_start_collides_with_wizard_saved_meanwhile_starts_it(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    E9. Given el id de la web, que nadie ha guardado aún al mirar
    When: «Confirmar e iniciar» y, a la vez, el asistente guarda con ese id su partida sin
          empezar (guardar choca)
    Then: sigue el camino de iniciar la guardada: en juego, `created`
    """
    from src.shared.domain.value_objects.scoring_format import ScoringFormat

    creator, friends, course = await _jugadores(user_uow, social_uow, golf_course_uow, amigos=1)
    guardada = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creator.id,
        golf_course_id=course.id,
        scoring_format=ScoringFormat.STABLEFORD,
        creator_tee_color=TeeColor.WHITE,
        creator_tee_gender=Gender.MALE,
        from_wizard=True,
    )
    async with qm_uow:
        await qm_uow.quick_matches.add(guardada)
    caso = _caso(qm_uow, golf_course_uow, social_uow, user_uow)
    from src.modules.quick_match.application.use_cases import (
        create_and_start_quick_match_use_case as modulo,
    )

    original = modulo.la_que_ya_hay
    vistas: list = []

    async def no_la_ve_la_primera_vez(uow, quick_match_id, creator_id):
        vistas.append(1)
        return None if len(vistas) == 1 else await original(uow, quick_match_id, creator_id)

    modulo.la_que_ya_hay = no_la_ve_la_primera_vez
    try:
        resultado = await caso.execute(
            _peticion(
                creator,
                course,
                friends=[_amigo(friends[0])],
                quick_match_id=guardada.id.value,
                match_format=None,
                scoring_format="STABLEFORD",
            )
        )
    finally:
        modulo.la_que_ya_hay = original

    assert len(vistas) == 2
    assert resultado.created is True
    assert resultado.quick_match.status == "IN_PROGRESS"
    assert resultado.quick_match.id == guardada.id.value
