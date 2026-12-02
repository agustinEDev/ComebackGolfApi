"""
Lo que se guarda en una partida rápida con una cuenta dentro la exige activa y sin
anonimizar, y la bloquea en su transacción (2 dic 2026, ADR-059).

| Caso | Situación                                           | Resultado                              |
|------|-----------------------------------------------------|----------------------------------------|
| Q1   | crear con la cuenta de quien crea ya inactiva       | AccountNoLongerActiveError (401), nada |
| Q2   | crear y empezar con un amigo desactivado            | FriendUserNotFoundError (404), nada    |
| Q3   | añadir a un amigo desactivado                       | FriendUserNotFoundError, sin añadirlo  |
| Q4   | añadir con la cuenta de quien crea ya inactiva      | AccountNoLongerActiveError             |
| Q5   | con todo activo                                     | se bloquean las cuentas y se guarda    |
| Q6   | añadir sin ser quien la creó, amigo desactivado     | NotQuickMatchCreatorError (antes)      |
"""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.modules.quick_match.application.dto.quick_match_dto import (
    AddParticipantRequestDTO,
    CreateAndStartQuickMatchRequestDTO,
    CreateQuickMatchRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    FriendUserNotFoundError,
    NotQuickMatchCreatorError,
)
from src.modules.quick_match.application.use_cases.add_friend_to_quick_match_use_case import (
    AddFriendToQuickMatchUseCase,
)
from src.modules.quick_match.application.use_cases.create_and_start_quick_match_use_case import (
    CreateAndStartQuickMatchUseCase,
)
from src.modules.quick_match.application.use_cases.create_quick_match_use_case import (
    CreateQuickMatchUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.user.domain.errors.user_errors import AccountNoLongerActiveError
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.match_format import MatchFormat
from tests.unit.modules.quick_match.conftest import (
    create_accepted_friendship,
    create_golf_course,
    create_user,
    unique_email,
)

pytestmark = pytest.mark.asyncio


async def _deja(user_uow, user, como: str) -> None:
    async with user_uow:
        guardada = await user_uow.users.find_by_id(user.id)
        if como == "anonimizada":
            guardada.anonimiza(ahora_utc_sin_zona())
        else:
            guardada.deactivate()
        await user_uow.users.save(guardada)


def _espia(user_uow) -> AsyncMock:
    espia = AsyncMock(side_effect=user_uow.users.lock_active)
    user_uow.users.lock_active = espia
    return espia


async def _partidas(qm_uow, user) -> list[QuickMatch]:
    async with qm_uow:
        return await qm_uow.quick_matches.list_for_user(user.id)


# --- Q1 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("como", ["anonimizada", "desactivada"])
async def test_crear_con_la_cuenta_inactiva_da_401_y_no_guarda(
    qm_uow, golf_course_uow, user_uow, como
):
    """
    Given: La cuenta de quien crea, anonimizada o desactivada a mitad de la petición
    When: Crea una partida rápida
    Then: AccountNoLongerActiveError y ninguna partida guardada
    """
    creator = await create_user(user_uow, unique_email("c"))
    course = await create_golf_course(golf_course_uow, creator.id)
    await _deja(user_uow, creator, como)

    with pytest.raises(AccountNoLongerActiveError):
        await CreateQuickMatchUseCase(qm_uow, golf_course_uow, user_uow).execute(
            CreateQuickMatchRequestDTO(
                creator_id=creator.id.value,
                golf_course_id=course.id.value,
                match_format="SINGLES",
            )
        )

    assert await _partidas(qm_uow, creator) == []


async def test_crear_con_la_cuenta_activa_la_bloquea(qm_uow, golf_course_uow, user_uow):
    """Given: una cuenta activa / When: crea / Then: su cuenta se bloquea y se guarda."""
    creator = await create_user(user_uow, unique_email("c"))
    course = await create_golf_course(golf_course_uow, creator.id)
    espia = _espia(user_uow)

    await CreateQuickMatchUseCase(qm_uow, golf_course_uow, user_uow).execute(
        CreateQuickMatchRequestDTO(
            creator_id=creator.id.value, golf_course_id=course.id.value, match_format="SINGLES"
        )
    )

    espia.assert_any_await(creator.id)
    assert len(await _partidas(qm_uow, creator)) == 1


# --- Q2 ---------------------------------------------------------------------------------


def _empieza(creator, course, friend) -> CreateAndStartQuickMatchRequestDTO:
    return CreateAndStartQuickMatchRequestDTO(
        quick_match_id=uuid4(),
        creator_id=creator.id.value,
        golf_course_id=course.id.value,
        match_format="SINGLES",
        creator_tee_color="WHITE",
        creator_tee_gender="MALE",
        scorer_user_ids=[creator.id.value],
        participants=[
            {
                "kind": "FRIEND",
                "friend_user_id": friend.id.value,
                "tee_color": "YELLOW",
                "tee_gender": "MALE",
            }
        ],
    )


@pytest.mark.parametrize(
    ("quien", "error"),
    [("amigo", FriendUserNotFoundError), ("creador", AccountNoLongerActiveError)],
)
async def test_crear_y_empezar_con_una_cuenta_desactivada_no_guarda(
    qm_uow, golf_course_uow, social_uow, user_uow, quien, error
):
    """
    Given: Un amigo desactivado por el administrador (sigue siendo amigo), o la cuenta
           de quien crea desactivada a mitad
    When: Crea y empieza la partida con él
    Then: FriendUserNotFoundError para el amigo, AccountNoLongerActiveError para quien
          crea; ninguna partida guardada
    """
    creator = await create_user(user_uow, unique_email("c"), handicap=12.0)
    friend = await create_user(user_uow, unique_email("f"), handicap=20.0)
    await create_accepted_friendship(social_uow, creator.id, friend.id)
    course = await create_golf_course(golf_course_uow, creator.id)
    await _deja(user_uow, friend if quien == "amigo" else creator, "desactivada")
    caso = CreateAndStartQuickMatchUseCase(qm_uow, golf_course_uow, social_uow, user_uow)

    with pytest.raises(error):
        await caso.execute(_empieza(creator, course, friend))

    assert await _partidas(qm_uow, creator) == []


async def test_crear_y_empezar_con_todo_activo_bloquea_las_cuentas(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """Given: creador y amigo activos / When: crea y empieza / Then: bloquea las dos."""
    creator = await create_user(user_uow, unique_email("c"), handicap=12.0)
    friend = await create_user(user_uow, unique_email("f"), handicap=20.0)
    await create_accepted_friendship(social_uow, creator.id, friend.id)
    course = await create_golf_course(golf_course_uow, creator.id)
    espia = _espia(user_uow)

    await CreateAndStartQuickMatchUseCase(qm_uow, golf_course_uow, social_uow, user_uow).execute(
        _empieza(creator, course, friend)
    )

    espia.assert_any_await(creator.id)
    espia.assert_any_await(friend.id)


# --- Q3 / Q4 / Q5 -----------------------------------------------------------------------


async def _pendiente(qm_uow, golf_course_uow, creator) -> QuickMatch:
    course = await create_golf_course(golf_course_uow, creator.id)
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creator.id,
        golf_course_id=course.id,
        match_format=MatchFormat.SINGLES,
    )
    async with qm_uow:
        await qm_uow.quick_matches.add(partida)
    return partida


@pytest.mark.parametrize(
    ("quien", "error"),
    [("amigo", FriendUserNotFoundError), ("creador", AccountNoLongerActiveError)],
)
async def test_anadir_con_una_cuenta_desactivada_no_lo_anade(
    qm_uow, golf_course_uow, social_uow, user_uow, quien, error
):
    """
    Given: Una partida pendiente y un amigo; uno de los dos, desactivado
    When: Quien la creó añade al amigo
    Then: El error de cada uno, y la partida sigue con un solo jugador
    """
    creator = await create_user(user_uow, unique_email("c"))
    friend = await create_user(user_uow, unique_email("f"))
    await create_accepted_friendship(social_uow, creator.id, friend.id)
    partida = await _pendiente(qm_uow, golf_course_uow, creator)
    await _deja(user_uow, friend if quien == "amigo" else creator, "desactivada")

    with pytest.raises(error):
        await AddFriendToQuickMatchUseCase(qm_uow, social_uow, user_uow, golf_course_uow).execute(
            AddParticipantRequestDTO(
                quick_match_id=partida.id.value,
                requester_id=creator.id.value,
                friend_user_id=friend.id.value,
            )
        )

    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(partida.id)
    assert len(guardada.participants) == 1


async def test_anadir_con_todo_activo_bloquea_las_dos_cuentas(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """Given: creador y amigo activos / When: lo añade / Then: bloquea las dos y entra."""
    creator = await create_user(user_uow, unique_email("c"))
    friend = await create_user(user_uow, unique_email("f"))
    await create_accepted_friendship(social_uow, creator.id, friend.id)
    partida = await _pendiente(qm_uow, golf_course_uow, creator)
    espia = _espia(user_uow)

    respuesta = await AddFriendToQuickMatchUseCase(
        qm_uow, social_uow, user_uow, golf_course_uow
    ).execute(
        AddParticipantRequestDTO(
            quick_match_id=partida.id.value,
            requester_id=creator.id.value,
            friend_user_id=friend.id.value,
        )
    )

    assert len(respuesta.participants) == 2
    espia.assert_any_await(creator.id)
    espia.assert_any_await(friend.id)


async def test_anadir_sin_ser_quien_la_creo_no_dice_nada_de_las_cuentas(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    Given: Una partida de Ana, y Luis (que no la creó) con un amigo desactivado
    When: Luis intenta añadir a ese amigo
    Then: NotQuickMatchCreatorError, no FriendUserNotFoundError: primero se mira que la
          partida sea suya, y solo entonces el estado de las cuentas (revisión del 2 dic)
    """
    ana = await create_user(user_uow, unique_email("a"))
    luis = await create_user(user_uow, unique_email("l"))
    amigo = await create_user(user_uow, unique_email("f"))
    await create_accepted_friendship(social_uow, luis.id, amigo.id)
    partida = await _pendiente(qm_uow, golf_course_uow, ana)
    await _deja(user_uow, amigo, "desactivada")

    with pytest.raises(NotQuickMatchCreatorError):
        await AddFriendToQuickMatchUseCase(qm_uow, social_uow, user_uow, golf_course_uow).execute(
            AddParticipantRequestDTO(
                quick_match_id=partida.id.value,
                requester_id=luis.id.value,
                friend_user_id=amigo.id.value,
            )
        )
