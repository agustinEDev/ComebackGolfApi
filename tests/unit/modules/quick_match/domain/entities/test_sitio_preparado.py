"""
El sitio preparado de un invitado por WhatsApp (ADR-067, 15 dic 2026): al abrir el formulario
del asistente se guarda un hueco sin nombre ni barra, con su enlace; al «Añadir y enviar» se
le pone nombre y barra.

| Caso | Situación                                          | Resultado                              |
|------|----------------------------------------------------|----------------------------------------|
| S1   | El creador prepara un sitio, sin empezar           | Un hueco preparado: sin nombre ni barra|
|      |                                                    | y ocupa su plaza                       |
| S2   | Preparar con la partida empezada                   | InvalidQuickMatchStatusViolation       |
| S3   | Confirmarlo con nombre, apellidos y barra          | Un hueco normal, con su nombre limpio  |
| S4   | Confirmar algo que no es un hueco libre            | SlotNotAvailableViolation              |
| S5   | Empezar con un sitio sin confirmar                 | UnconfirmedSlotViolation               |
| S6   | Ocupar un sitio sin confirmar con su enlace        | SlotNotAvailableViolation              |
| S7   | Confirmarlo en un equipo lleno                     | QuickMatchFullViolation                |
| S8   | Un preparado sin hueco, o con cuenta               | ValueError                             |
| S9   | Confirmar con un nombre que queda vacío            | ValueError                             |
"""

from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    InvalidQuickMatchStatusViolation,
    QuickMatchFullViolation,
    SlotNotAvailableViolation,
    UnconfirmedSlotViolation,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.scoring_format import ScoringFormat


def _partida(formato=None) -> QuickMatch:
    return QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=UserId(uuid4()),
        golf_course_id=GolfCourseId(uuid4()),
        match_format=formato,
        scoring_format=None if formato else ScoringFormat.STABLEFORD,
    )


def _sitio() -> ParticipantId:
    return ParticipantId(uuid4())


def test_prepare_slot_pending_without_name_nor_tee():
    """
    S1. Given una partida sin empezar
    When: el creador prepara un sitio
    Then: un hueco preparado, sin nombre ni barra, que ocupa su plaza
    """
    partida = _partida()
    sitio = _sitio()
    libres = partida.free_places()

    partida.prepare_slot(sitio)

    hueco = partida.find_participant(sitio)
    assert hueco.prepared and hueco.reserved_for_link and hueco.is_open_slot
    assert (hueco.first_name, hueco.tee_color) == (None, None)
    assert partida.free_places() == libres - 1


def test_prepare_slot_started_raises():
    """
    S2. Given una partida empezada
    When: el creador prepara un sitio
    Then: InvalidQuickMatchStatusViolation
    """
    partida = _partida()
    partida.start([partida.creator_participant_id])

    with pytest.raises(InvalidQuickMatchStatusViolation):
        partida.prepare_slot(_sitio())


def test_confirm_slot_names_it_and_sets_its_tee():
    """
    S3. Given un sitio preparado
    When: se confirma con «<b>Juan</b>», «Pérez» y la barra blanca
    Then: un hueco normal (ya no preparado), con su nombre limpio y su barra
    """
    partida = _partida()
    sitio = _sitio()
    partida.prepare_slot(sitio)

    partida.confirm_slot(sitio, "<b>Juan</b>", "Pérez", TeeColor.WHITE, Gender.MALE)

    hueco = partida.find_participant(sitio)
    assert not hueco.prepared and hueco.is_open_slot
    assert (hueco.first_name, hueco.last_name) == ("Juan", "Pérez")
    assert (hueco.tee_color, hueco.tee_gender) == (TeeColor.WHITE, Gender.MALE)


def test_confirm_slot_not_a_free_slot_raises():
    """
    S4. Given el creador, un invitado normal, un sitio que no existe y un hueco ocupado
    When: se confirma cada uno
    Then: SlotNotAvailableViolation
    """
    partida = _partida()
    normal = QuickMatchParticipant.for_guest("Eva", "Gil")
    partida.add_participant(normal)
    hueco = QuickMatchParticipant.for_guest(
        "Luis", None, tee_color=TeeColor.WHITE, reserved_for_link=True
    )
    partida.add_participant(hueco)
    partida.claim_slot(hueco.participant_id, UserId(uuid4()), uuid4(), ahora_utc_sin_zona())

    for quien in (partida.creator_participant_id, normal.participant_id, _sitio()):
        with pytest.raises(SlotNotAvailableViolation):
            partida.confirm_slot(quien, "Juan", None, TeeColor.WHITE, None)


def test_start_with_unconfirmed_slot_raises():
    """
    S5. Given una partida con un sitio preparado sin confirmar
    When: se empieza
    Then: UnconfirmedSlotViolation; confirmado, empieza
    """
    partida = _partida()
    sitio = _sitio()
    partida.prepare_slot(sitio)

    with pytest.raises(UnconfirmedSlotViolation):
        partida.start([partida.creator_participant_id])
    partida.confirm_slot(sitio, "Juan", None, TeeColor.WHITE, Gender.MALE)
    partida.start([partida.creator_participant_id])

    assert partida.status.is_in_progress()


def test_claim_unconfirmed_slot_raises():
    """
    S6. Given un sitio preparado, sin nombre ni barra
    When: alguien lo ocupa con su enlace
    Then: SlotNotAvailableViolation: su enlace no vale hasta confirmarlo
    """
    partida = _partida()
    sitio = _sitio()
    partida.prepare_slot(sitio)

    with pytest.raises(SlotNotAvailableViolation):
        partida.claim_slot(sitio, UserId(uuid4()), uuid4(), ahora_utc_sin_zona())


def test_confirm_slot_into_full_team_raises():
    """
    S7. Given un fourball con el equipo B ya lleno y un sitio en el A
    When: se confirma el sitio en el B
    Then: QuickMatchFullViolation; en el A, sí
    """
    partida_fb = _partida(MatchFormat.FOURBALL)
    partida_fb.assign_team(partida_fb.creator_participant_id, "A")
    for nombre in ("Eva", "Ana"):
        partida_fb.add_participant(QuickMatchParticipant.for_guest(nombre, "Gil", team="B"))
    sitio = _sitio()
    partida_fb.prepare_slot(sitio, team="A")

    with pytest.raises(QuickMatchFullViolation):
        partida_fb.confirm_slot(sitio, "Juan", None, TeeColor.WHITE, None, team="B")
    partida_fb.confirm_slot(sitio, "Juan", None, TeeColor.WHITE, None, team="A")

    assert partida_fb.find_participant(sitio).team == "A"


def test_prepared_without_slot_or_with_account_raises():
    """
    S8. Given un participante preparado que no guarda un hueco, o con cuenta
    When: se crea
    Then: ValueError
    """
    with pytest.raises(ValueError):
        QuickMatchParticipant(
            participant_id=_sitio(),
            user_id=None,
            first_name=None,
            last_name=None,
            handicap=None,
            prepared=True,
        )
    with pytest.raises(ValueError):
        QuickMatchParticipant(
            participant_id=_sitio(),
            user_id=UserId(uuid4()),
            first_name=None,
            last_name=None,
            handicap=None,
            reserved_for_link=True,
            prepared=True,
        )


def test_confirm_slot_name_empty_after_cleaning_raises():
    """
    S9. Given un sitio preparado
    When: se confirma con un nombre que se queda vacío al limpiarlo
    Then: ValueError que lo dice, y sigue preparado
    """
    partida = _partida()
    sitio = _sitio()
    partida.prepare_slot(sitio)

    # Con lo que se dice (sin las etiquetas no queda nombre), no un «requiere first_name»
    with pytest.raises(ValueError, match="etiquetas"):
        partida.confirm_slot(sitio, "<b></b>", None, TeeColor.WHITE, None)

    assert partida.find_participant(sitio).prepared
