"""
El sitio de un invitado por WhatsApp en el asistente (ADR-067, 15 dic 2026): se prepara al
abrir el formulario (sin nombre ni barra) y se confirma al «Añadir y enviar».

| Caso | Situación                                          | Resultado                              |
|------|----------------------------------------------------|----------------------------------------|
| U1   | El creador lo prepara; reintenta con el mismo id   | `prepared`, sin nombre; uno solo; el   |
|      |                                                    | reintento, `created` false             |
| U2   | Otro lo prepara / la partida no existe             | NotQuickMatchCreatorError / NotFound   |
| U3   | Confirmarlo con nombre, apellidos y barra          | Con su nombre y barra, ya no preparado |
| U4   | Confirmarlo con una barra que el campo no tiene,   | InvalidTeeSelectionError /             |
|      | un nombre que queda vacío, o siendo otro           | InvalidParticipantError / 403          |
| U5   | Alguien entra con el enlace de un sitio preparado  | SLOT_TAKEN (el enlace dice CLOSED)     |
| U6   | La ficha del enlace                                | El sitio, marcado como preparado       |
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.quick_match.application.dto.quick_match_dto import (
    ClaimReservedSlotRequestDTO,
    ConfirmSlotRequestDTO,
    CreateQuickMatchRequestDTO,
    GetQuickMatchInviteCardRequestDTO,
    PrepareSlotRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    HuecoReservadoNoDisponibleError,
    InvalidParticipantError,
    InvalidTeeSelectionError,
    NotQuickMatchCreatorError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.use_cases.claim_reserved_slot_use_case import (
    ClaimReservedSlotUseCase,
)
from src.modules.quick_match.application.use_cases.confirm_slot_use_case import (
    ConfirmSlotUseCase,
)
from src.modules.quick_match.application.use_cases.create_quick_match_use_case import (
    CreateQuickMatchUseCase,
)
from src.modules.quick_match.application.use_cases.get_quick_match_invite_card_use_case import (
    GetQuickMatchInviteCardUseCase,
)
from src.modules.quick_match.application.use_cases.prepare_slot_use_case import (
    PrepareSlotUseCase,
)
from src.shared.domain.value_objects.motivo_del_hueco import MotivoDelHueco
from tests.unit.modules.quick_match.conftest import create_golf_course, create_user

pytestmark = pytest.mark.asyncio


async def _partida(qm_uow, golf_course_uow, user_uow, correo):
    ana = await create_user(user_uow, correo)
    campo = await create_golf_course(golf_course_uow, ana.id)
    creada = await CreateQuickMatchUseCase(qm_uow, golf_course_uow, user_uow).execute(
        CreateQuickMatchRequestDTO(
            creator_id=ana.id.value,
            golf_course_id=campo.id.value,
            scoring_format="STABLEFORD",
            from_wizard=True,
        )
    )
    return ana, creada.quick_match


def _prepara(qm_uow, user_uow, partida, quien, sitio):
    return PrepareSlotUseCase(qm_uow, user_uow).execute(
        PrepareSlotRequestDTO(
            quick_match_id=partida.id, requester_id=quien.id.value, participant_id=sitio
        )
    )


def _confirma(qm_uow, user_uow, golf_course_uow, partida, quien, sitio, **mas):
    datos = {
        "first_name": "Juan",
        "last_name": "Pérez",
        "tee_color": "WHITE",
        "tee_gender": "MALE",
        **mas,
    }
    return ConfirmSlotUseCase(qm_uow, user_uow, golf_course_uow).execute(
        ConfirmSlotRequestDTO(
            quick_match_id=partida.id, requester_id=quien.id.value, participant_id=sitio, **datos
        )
    )


async def test_prepare_slot_by_creator_prepared_once(qm_uow, golf_course_uow, user_uow):
    """
    U1. Given la partida sin empezar de Ana
    When: Ana prepara un sitio con el id de la web, y lo vuelve a pedir con el mismo id
    Then: un participante `prepared`, sin nombre ni barra, y uno solo
    """
    ana, partida = await _partida(qm_uow, golf_course_uow, user_uow, "u1@test.com")
    sitio = uuid4()

    primera = await _prepara(qm_uow, user_uow, partida, ana, sitio)
    otra_vez = await _prepara(qm_uow, user_uow, partida, ana, sitio)

    assert (primera.created, otra_vez.created) == (True, False)
    suyos = [p for p in otra_vez.quick_match.participants if p.participant_id == sitio]
    assert len(suyos) == 1
    assert suyos[0].prepared and suyos[0].reserved_for_link
    assert (suyos[0].first_name, suyos[0].tee_color) == (None, None)


async def test_prepare_slot_not_creator_or_missing_raises(qm_uow, golf_course_uow, user_uow):
    """
    U2. Given la partida de Ana
    When: Bea prepara un sitio en ella, o alguien en una que no existe
    Then: NotQuickMatchCreatorError / QuickMatchNotFoundError
    """
    _, partida = await _partida(qm_uow, golf_course_uow, user_uow, "u2@test.com")
    bea = await create_user(user_uow, "u2b@test.com")

    with pytest.raises(NotQuickMatchCreatorError):
        await _prepara(qm_uow, user_uow, partida, bea, uuid4())
    with pytest.raises(QuickMatchNotFoundError):
        await _prepara(qm_uow, user_uow, SimpleNamespace(id=uuid4()), bea, uuid4())


async def test_confirm_slot_names_it_with_its_tee(qm_uow, golf_course_uow, user_uow):
    """
    U3. Given un sitio preparado
    When: Ana lo confirma con «Juan», «Pérez» y la barra blanca
    Then: el hueco lleva su nombre y su barra, y ya no está preparado
    """
    ana, partida = await _partida(qm_uow, golf_course_uow, user_uow, "u3@test.com")
    sitio = uuid4()
    await _prepara(qm_uow, user_uow, partida, ana, sitio)

    respuesta = await _confirma(qm_uow, user_uow, golf_course_uow, partida, ana, sitio)

    suyo = next(p for p in respuesta.participants if p.participant_id == sitio)
    assert (suyo.first_name, suyo.last_name, suyo.tee_color) == ("Juan", "Pérez", "WHITE")
    assert suyo.reserved_for_link and not suyo.prepared


@pytest.mark.parametrize("caso", ["barra", "nombre", "otro"])
async def test_confirm_slot_invalid_raises(qm_uow, golf_course_uow, user_uow, caso):
    """
    U4. Given un sitio preparado
    When: se confirma con una barra que el campo no tiene, con un nombre que queda vacío al
          limpiarlo, o lo confirma otro
    Then: InvalidTeeSelectionError, InvalidParticipantError o NotQuickMatchCreatorError, y
          sigue preparado
    """
    ana, partida = await _partida(qm_uow, golf_course_uow, user_uow, f"u4{caso}@test.com")
    bea = await create_user(user_uow, f"u4b{caso}@test.com")
    sitio = uuid4()
    await _prepara(qm_uow, user_uow, partida, ana, sitio)
    errores = {
        "barra": (InvalidTeeSelectionError, ana, {"tee_color": "RED"}),
        "nombre": (InvalidParticipantError, ana, {"first_name": "<b></b>"}),
        "otro": (NotQuickMatchCreatorError, bea, {}),
    }
    error, quien, mas = errores[caso]

    with pytest.raises(error):
        await _confirma(qm_uow, user_uow, golf_course_uow, partida, quien, sitio, **mas)

    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(
            __import__(
                "src.modules.quick_match.domain.value_objects.quick_match_id",
                fromlist=["QuickMatchId"],
            ).QuickMatchId(partida.id)
        )
    assert next(p for p in guardada.participants if p.participant_id.value == sitio).prepared


async def test_claim_prepared_slot_slot_taken(qm_uow, golf_course_uow, user_uow):
    """
    U5. Given un sitio preparado, sin nombre ni barra
    When: Juan entra con su enlace
    Then: SLOT_TAKEN (el enlace dice CLOSED): no vale hasta confirmarlo
    """
    ana, partida = await _partida(qm_uow, golf_course_uow, user_uow, "u5@test.com")
    juan = await create_user(user_uow, "u5j@test.com")
    sitio = uuid4()
    await _prepara(qm_uow, user_uow, partida, ana, sitio)

    class _SinBloqueos:
        async def hay_bloqueo(self, *_):
            return False

    with pytest.raises(HuecoReservadoNoDisponibleError) as error:
        await ClaimReservedSlotUseCase(qm_uow, user_uow, _SinBloqueos()).execute(
            ClaimReservedSlotRequestDTO(
                quick_match_id=partida.id,
                user_id=juan.id.value,
                invite_link_id=uuid4(),
                participant_id=sitio,
            )
        )

    assert error.value.motivo is MotivoDelHueco.SLOT_TAKEN


async def test_card_prepared_slot_marked(qm_uow, golf_course_uow, user_uow):
    """
    U6. Given un sitio preparado y otro ya confirmado
    When: se pide la ficha del enlace
    Then: los dos son huecos (los dos tienen enlace), el preparado marcado
    """
    ana, partida = await _partida(qm_uow, golf_course_uow, user_uow, "u6@test.com")
    preparado, confirmado = uuid4(), uuid4()
    await _prepara(qm_uow, user_uow, partida, ana, preparado)
    await _prepara(qm_uow, user_uow, partida, ana, confirmado)
    await _confirma(qm_uow, user_uow, golf_course_uow, partida, ana, confirmado)

    ficha = await GetQuickMatchInviteCardUseCase(qm_uow).execute(
        GetQuickMatchInviteCardRequestDTO(quick_match_id=partida.id)
    )

    assert {(h.participant_id, h.prepared) for h in ficha.reserved_slots} == {
        (preparado, True),
        (confirmado, False),
    }
