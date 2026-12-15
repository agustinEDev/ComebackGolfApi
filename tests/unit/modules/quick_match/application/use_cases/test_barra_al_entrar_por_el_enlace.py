"""
La barra al ocupar el hueco con el enlace personal (ADR-067, decisión del 14 dic 2026): el
creador le puso una; quien entra puede quedarse con ella o cambiarla.

| Caso | Situación                                        | Resultado                               |
|------|--------------------------------------------------|-----------------------------------------|
| T1   | Sin barra                                        | La del hueco; no se mira el campo       |
| T2   | La misma                                         | La del hueco; no se mira el campo       |
| T3   | Otra que el campo tiene                          | Juega con ella                          |
| T4   | Una que el campo no tiene                        | InvalidTeeSelectionError; el hueco      |
|      |                                                  | sigue libre                             |
| T6   | En juego, otra (aunque el campo la tenga)        | TeeLockedError: sin empezar, solo; el   |
|      |                                                  | hueco sigue libre. La misma, entra      |
| T7   | Ya en su hueco, pide otra                        | `already_in`, sin cambiar nada          |
| T8   | Cuenta sin género y una barra con género         | Entra: la barra dice el género          |
| T10  | Una barra OTHER del campo (con identificador     | Entra con ella: se busca por color y    |
|      | guardado, que el cuerpo no trae)                 | género, como al repartir los golpes     |
| T9   | Mirarla antes de ocupar (su caso de uso, sin     | Otra que no tiene: InvalidTee; la misma |
|      | bloquear nada)                                   | o ninguna: sin mirar el campo; partida o|
|      |                                                  | hueco que ya no están: nada; empezada,  |
|      |                                                  | TeeLockedError                          |
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.dto.quick_match_dto import ClaimReservedSlotRequestDTO
from src.modules.quick_match.application.exceptions import InvalidTeeSelectionError
from src.modules.quick_match.application.use_cases.claim_reserved_slot_use_case import (
    ClaimReservedSlotUseCase,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.gender import Gender
from tests.unit.modules.quick_match.application.use_cases.test_reserved_slots_use_cases import (
    ENLACE,
    _Bloqueos,
    _Buzon,
    _Cuentas,
    _guarda,
    _leer,
    _partida,
)
from tests.unit.modules.quick_match.conftest import create_user

pytestmark = pytest.mark.asyncio


class _Campos:
    """Los campos, contando cuántas veces se miran."""

    def __init__(self, golf_course_uow):
        self._uow = golf_course_uow
        self.miradas = 0
        self.golf_courses = self

    async def __aenter__(self):
        await self._uow.__aenter__()
        return self

    async def __aexit__(self, *args):
        return await self._uow.__aexit__(*args)

    async def find_by_id(self, golf_course_id):
        self.miradas += 1
        return await self._uow.golf_courses.find_by_id(golf_course_id)


def _ocupar(qm_uow, campos, cuentas=None):
    return ClaimReservedSlotUseCase(
        qm_uow,
        SimpleNamespace(users=cuentas or _Cuentas()),
        bloqueos=_Bloqueos(),
        buzon=_Buzon(),
        campos=campos,
    )


def _pide(partida, quien, hueco, barra=(None, None)):
    return ClaimReservedSlotRequestDTO(
        quick_match_id=partida.id.value,
        user_id=quien.value,
        invite_link_id=ENLACE,
        participant_id=hueco.participant_id.value,
        tee_color=barra[0],
        tee_gender=barra[1],
    )


async def _suya(qm_uow, partida, quien):
    return (await _leer(qm_uow, partida)).find_participant(ParticipantId(quien.value))


@pytest.mark.parametrize("barra", [(None, None), ("WHITE", "MALE")])
async def test_without_tee_or_the_same_keeps_the_slot_one(qm_uow, golf_course_uow, user_uow, barra):
    """T1, T2"""
    creador = await create_user(user_uow, f"t1{barra[0]}@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    campos = _Campos(golf_course_uow)
    juan = UserId(uuid4())

    await _ocupar(qm_uow, campos).execute(_pide(partida, juan, hueco, barra))

    suya = await _suya(qm_uow, partida, juan)
    assert (suya.tee_color, suya.tee_gender) == (TeeColor.WHITE, Gender.MALE)
    assert campos.miradas == 0


async def test_another_tee_of_the_course_is_his(qm_uow, golf_course_uow, user_uow):
    """T3"""
    creador = await create_user(user_uow, "t3@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    campos = _Campos(golf_course_uow)
    juan = UserId(uuid4())

    await _ocupar(qm_uow, campos).execute(_pide(partida, juan, hueco, ("YELLOW", "MALE")))

    suya = await _suya(qm_uow, partida, juan)
    assert (suya.tee_color, suya.tee_gender) == (TeeColor.YELLOW, Gender.MALE)
    assert suya.claimed_slot.tee_color is TeeColor.WHITE
    assert campos.miradas == 1


@pytest.mark.parametrize("barra", [("RED", "FEMALE"), ("YELLOW", "FEMALE")])
async def test_a_tee_the_course_does_not_have_is_refused(qm_uow, golf_course_uow, user_uow, barra):
    """T4"""
    creador = await create_user(user_uow, f"t4{barra[0]}{barra[1]}@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)

    with pytest.raises(InvalidTeeSelectionError):
        await _ocupar(qm_uow, _Campos(golf_course_uow)).execute(
            _pide(partida, UserId(uuid4()), hueco, barra)
        )

    assert (await _leer(qm_uow, partida)).open_slots() == [hueco]


async def test_in_play_another_tee_is_locked_but_the_same_one_enters(
    qm_uow, golf_course_uow, user_uow
):
    """T6"""
    from src.modules.quick_match.application.exceptions import TeeLockedError

    creador = await create_user(user_uow, "t6@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    partida.start([partida.creator_participant_id])
    partida.freeze_handicaps({})
    await _guarda(qm_uow, partida)
    campos = _Campos(golf_course_uow)

    with pytest.raises(TeeLockedError) as error:
        await _ocupar(qm_uow, campos).execute(
            _pide(partida, UserId(uuid4()), hueco, ("YELLOW", "MALE"))
        )
    assert error.value.error_code == "TEE_LOCKED"
    assert (await _leer(qm_uow, partida)).open_slots() == [hueco]
    assert campos.miradas == 0
    juan = UserId(uuid4())
    await _ocupar(qm_uow, campos).execute(_pide(partida, juan, hueco, ("WHITE", "MALE")))

    suya = await _suya(qm_uow, partida, juan)
    assert suya.tee_color is TeeColor.WHITE
    assert suya.handicap_frozen and suya.starting_handicap == 18.4


async def test_already_in_his_slot_asking_another_tee_changes_nothing(
    qm_uow, golf_course_uow, user_uow
):
    """T7"""
    creador = await create_user(user_uow, "t7@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    campos = _Campos(golf_course_uow)
    juan = UserId(uuid4())
    await _ocupar(qm_uow, campos).execute(_pide(partida, juan, hueco))

    respuesta = await _ocupar(qm_uow, campos).execute(
        _pide(partida, juan, hueco, ("YELLOW", "MALE"))
    )

    assert respuesta.already_in is True
    assert (await _suya(qm_uow, partida, juan)).tee_color is TeeColor.WHITE


async def test_account_without_gender_enters_with_a_tee_that_has_it(
    qm_uow, golf_course_uow, user_uow
):
    """T8"""
    from dataclasses import replace

    creador = await create_user(user_uow, "t8@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    # Un hueco de antes, sin barra
    sin_barra = replace(hueco, tee_color=None, tee_gender=None)
    partida._participants = [
        sin_barra if p.participant_id == hueco.participant_id else p for p in partida.participants
    ]
    await _guarda(qm_uow, partida)
    juan = UserId(uuid4())

    respuesta = await _ocupar(
        qm_uow, _Campos(golf_course_uow), cuentas=_Cuentas(gender=None)
    ).execute(_pide(partida, juan, hueco, ("YELLOW", "MALE")))

    assert respuesta.already_in is False
    assert (await _suya(qm_uow, partida, juan)).tee_gender is Gender.MALE


async def test_checking_the_tee_before_claiming(qm_uow, golf_course_uow, user_uow):
    """T9"""
    from src.modules.quick_match.application.dto.quick_match_dto import CheckSlotTeeRequestDTO
    from src.modules.quick_match.application.exceptions import TeeLockedError
    from src.modules.quick_match.application.use_cases.check_slot_tee_use_case import (
        CheckSlotTeeUseCase,
    )

    creador = await create_user(user_uow, "t9@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    campos = _Campos(golf_course_uow)
    caso = CheckSlotTeeUseCase(qm_uow, campos)

    def pide(barra, partida_id=partida.id.value, hueco_id=hueco.participant_id.value):
        return CheckSlotTeeRequestDTO(
            quick_match_id=partida_id,
            participant_id=hueco_id,
            tee_color=barra[0],
            tee_gender=barra[1],
        )

    await caso.execute(pide((None, None)))
    await caso.execute(pide(("WHITE", "MALE")))
    assert campos.miradas == 0
    await caso.execute(pide(("YELLOW", "MALE")))
    assert campos.miradas == 1
    with pytest.raises(InvalidTeeSelectionError):
        await caso.execute(pide(("RED", "FEMALE")))
    await caso.execute(pide(("RED", "FEMALE"), partida_id=uuid4()))
    await caso.execute(pide(("RED", "FEMALE"), hueco_id=uuid4()))
    assert campos.miradas == 2
    partida.start([partida.creator_participant_id])
    await _guarda(qm_uow, partida)
    with pytest.raises(TeeLockedError):
        await caso.execute(pide(("YELLOW", "MALE")))
    await caso.execute(pide(("WHITE", "MALE")))
    assert (await _leer(qm_uow, partida)).open_slots() == [hueco]


async def test_an_other_tee_of_the_course_is_found_by_color_and_gender(
    qm_uow, golf_course_uow, user_uow
):
    """T10"""
    from src.modules.golf_course.domain.entities.golf_course import GolfCourse
    from src.modules.golf_course.domain.entities.hole import Hole
    from src.modules.golf_course.domain.entities.tee import Tee
    from src.modules.golf_course.domain.value_objects.course_type import CourseType
    from src.modules.quick_match.domain.entities.quick_match import QuickMatch
    from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
    from src.modules.quick_match.domain.value_objects.quick_match_participant import (
        QuickMatchParticipant,
    )
    from src.shared.domain.value_objects.country_code import CountryCode
    from src.shared.domain.value_objects.scoring_format import ScoringFormat

    creador = await create_user(user_uow, "t10@test.com")
    tees = [
        Tee(
            color=TeeColor.WHITE,
            gender=Gender.MALE,
            identifier="White",
            course_rating=72.0,
            slope_rating=130,
        ),
        Tee(
            color=TeeColor.OTHER,
            gender=Gender.MALE,
            identifier="Championship",
            course_rating=74.0,
            slope_rating=138,
        ),
    ]
    campo = GolfCourse.create(
        name="Campo con Championship",
        country_code=CountryCode("ES"),
        course_type=CourseType.STANDARD_18,
        creator_id=creador.id,
        tees=tees,
        holes=[Hole(number=i, par=4, stroke_index=i) for i in range(1, 19)],
    )
    campo.approve()
    async with golf_course_uow:
        await golf_course_uow.golf_courses.save(campo)
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creador.id,
        golf_course_id=campo.id,
        scoring_format=ScoringFormat.STABLEFORD,
    )
    hueco = QuickMatchParticipant.for_guest(
        "Juan",
        None,
        handicap=18.4,
        tee_color=TeeColor.WHITE,
        tee_gender=Gender.MALE,
        reserved_for_link=True,
    )
    partida.add_participant(hueco)
    async with qm_uow:
        await qm_uow.quick_matches.add(partida)
    juan = UserId(uuid4())

    await _ocupar(qm_uow, _Campos(golf_course_uow)).execute(
        _pide(partida, juan, hueco, ("OTHER", "MALE"))
    )

    assert (await _suya(qm_uow, partida, juan)).tee_color is TeeColor.OTHER
