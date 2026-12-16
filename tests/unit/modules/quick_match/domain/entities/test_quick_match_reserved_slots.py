"""
Huecos reservados para el enlace de invitación (ADR-066): el creador guarda el sitio de
«Juan» con su nombre y su hándicap, y Juan lo ocupa con su cuenta con el mismo enlace.

| Caso | Situación                                            | Resultado                              |
|------|------------------------------------------------------|----------------------------------------|
| H1   | Reservar un hueco (invitado marcado)                 | Cuenta como plaza; está libre          |
| H2   | Marca de reservado en un registrado                  | ValueError                             |
| H3   | Ocupar el hueco sin empezar                          | Su cuenta, mismo sitio, su hándicap    |
| H4   | Ocuparlo en juego                                    | Se queda el índice fijado; anota él    |
| H5   | Ocuparlo en juego, partida de antes de fijar         | El hándicap del invitado, como suyo    |
| H6   | Ocuparlo terminada dentro / fuera de 7x24 h          | Sí / SlotClaimWindowClosedViolation    |
| H7   | Cancelada                                            | SlotClaimWindowClosedViolation         |
| H8   | Un hueco ya ocupado, un invitado normal, uno que no  | SlotNotAvailableViolation              |
|      | existe                                               |                                        |
| H9   | Quien ya juega ocupa otro                            | DuplicateParticipantViolation          |
| H10  | Liberar: vuelve el invitado, él queda quitado        | Sin anotar, sin papelera ni marca      |
| H11  | Liberar a quien no ocupó un hueco                    | SlotNotClaimedViolation                |
| H12  | Liberar fuera de plazo                               | SlotClaimWindowClosedViolation         |
| H13  | Ocuparla terminada                                   | No anota: el reparto de una cerrada no |
|      |                                                      | cambia                                 |
| H14  | Ocuparlo sin empezar y empezar sin contarle entre    | Anota lo suyo, como si hubiera entrado |
|      | los anotadores                                       | en juego; sin repetirle si ya lo era   |
| H15  | Llena: el creador y 3 huecos ocupados antes de       | 4 anotadores, no más; y nunca más de   |
|      | empezar                                              | MAX_SCORERS al sumar a los que ocuparon|
| H16  | Ocupó y salió antes de empezar (liberado o se fue)   | No queda de anotador                   |
| H17  | Por parejas (fourball, foursomes), un hueco ocupado  | Se anota solo a sí mismo; el creador   |
|      | antes de empezar                                     | cubre al resto                         |
| H18  | Liberar en juego y que otro lo vuelva a ocupar       | El hueco libre lleva la marca de       |
|      |                                                      | liberado; al ocuparlo, se va           |
| H19  | Huecos liberados por el creador: en juego, terminada | El liberado, mientras se puede ocupar  |
|      | dentro / fuera de 48 h, cancelada; uno sin liberar   | (en juego, dentro); fuera o cancelada, |
|      |                                                      | ninguno; sin liberar, nunca            |
| H20  | Ocupado y vuelto a quedar libre sin «Liberar»: el    | Lleva la marca de libre tras ocuparse, |
|      | creador le quita, o se va él (sin empezar)           | pero no la de «Liberar» (lo anotado    |
|      |                                                      | sin cobertura no cambia)               |
"""

from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.domain.entities.quick_match import MAX_SCORERS, QuickMatch
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    DuplicateParticipantViolation,
    SlotClaimWindowClosedViolation,
    SlotNotAvailableViolation,
    SlotNotClaimedViolation,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.scoring_format import ScoringFormat

ENLACE = uuid4()


def _partida() -> tuple[QuickMatch, QuickMatchParticipant]:
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=UserId(uuid4()),
        golf_course_id=GolfCourseId(uuid4()),
        scoring_format=ScoringFormat.STABLEFORD,
    )
    hueco = QuickMatchParticipant.for_guest(
        "Juan",
        "Pérez",
        handicap=18.4,
        tee_color=TeeColor.YELLOW,
        tee_gender=Gender.MALE,
        reserved_for_link=True,
    )
    partida.add_participant(hueco)
    return partida, hueco


def _empezada(partida: QuickMatch) -> None:
    partida.start([partida.creator_participant_id])
    partida.freeze_handicaps({})


def test_reserved_slot_counts_as_a_place_and_is_open():
    """
    Given: una partida libre con el creador
    When: el creador reserva el hueco de Juan
    Then: ocupa una plaza y es un hueco libre, con su nombre (H1)
    """
    partida, hueco = _partida()

    assert partida.free_places() == 2
    assert partida.open_slots() == [hueco]
    assert hueco.is_open_slot
    assert hueco.claimed_slot is None


def test_reserved_mark_on_registered_participant_is_rejected():
    """
    Given: un registrado
    When: se marca como hueco reservado
    Then: ValueError: solo un invitado guarda un sitio (H2)
    """
    with pytest.raises(ValueError):
        QuickMatchParticipant(
            participant_id=ParticipantId.generate(),
            user_id=UserId(uuid4()),
            first_name=None,
            last_name=None,
            handicap=None,
            reserved_for_link=True,
        )


def test_normal_guest_is_not_an_open_slot():
    """
    Given: un invitado de los de siempre
    When: se mira si es un hueco
    Then: no lo es (H8)
    """
    assert not QuickMatchParticipant.for_guest("Ana", "Gil").is_open_slot


def test_claim_pending_slot_takes_its_place_with_account_handicap():
    """
    Given: el hueco de Juan sin empezar
    When: Juan lo ocupa con su cuenta
    Then: es él, en el mismo sitio y con sus barras; su hándicap, el de su cuenta (H3)
    """
    partida, hueco = _partida()
    juan = UserId(uuid4())

    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    yo = partida.participants[1]
    assert yo.user_id == juan
    assert yo.participant_id == ParticipantId(juan.value)
    assert yo.joined_via_link_id == ENLACE
    assert (yo.tee_color, yo.tee_gender) == (TeeColor.YELLOW, Gender.MALE)
    assert yo.custom_handicap is None and not yo.handicap_frozen
    assert yo.effective_handicap(9.1) == 9.1
    assert yo.claimed_slot is not None
    assert yo.claimed_slot.slot_id == hueco.participant_id
    assert (yo.claimed_slot.first_name, yo.claimed_slot.last_name) == ("Juan", "Pérez")
    assert yo.claimed_slot.handicap == 18.4
    assert partida.open_slots() == []
    assert partida.scorer_ids == []


def test_claim_started_slot_keeps_frozen_handicap_and_scores_himself():
    """
    Given: la partida empezada, con el índice de Juan fijado (18.4)
    When: Juan ocupa el hueco
    Then: juega con 18.4, no con el de su cuenta, y pasa a anotar (H4)
    """
    partida, hueco = _partida()
    _empezada(partida)
    juan = UserId(uuid4())

    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    yo = partida.find_participant(ParticipantId(juan.value))
    assert yo is not None
    assert yo.handicap_frozen and yo.starting_handicap == 18.4
    assert yo.effective_handicap(2.0) == 18.4
    assert partida.is_scorer(ParticipantId(juan.value))


def test_claim_started_slot_without_frozen_handicap_keeps_guest_handicap():
    """
    Given: una partida en juego de antes de fijar el índice (nadie fijado)
    When: Juan ocupa el hueco
    Then: juega con el hándicap del invitado, como el suyo de la partida (H5)
    """
    partida, hueco = _partida()
    partida.start([partida.creator_participant_id])
    juan = UserId(uuid4())

    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    yo = partida.find_participant(ParticipantId(juan.value))
    assert yo is not None and yo.effective_handicap(2.0) == 18.4


def test_claim_completed_slot_within_48_hours_and_not_after():
    """
    Given: la partida terminada (decisión del dueño, 12 dic 2026: 48 h, no los 7 días de
           reabrir)
    When: Juan la ocupa a las 47 h 59 min, y otra a las 48 h y un segundo
    Then: dentro, sí; fuera, SlotClaimWindowClosedViolation; y el plazo que se expone es
          el de 48 h, distinto del de reabrir
    """
    partida, hueco = _partida()
    _empezada(partida)
    fin = ahora_utc_sin_zona()
    partida.complete(fin)
    otra, hueco_otra = _partida()
    _empezada(otra)
    otra.complete(fin)

    assert partida.slot_claim_deadline == fin + timedelta(hours=48)
    assert partida.reopen_deadline == fin + timedelta(days=7)
    partida.claim_slot(
        hueco.participant_id, UserId(uuid4()), ENLACE, fin + timedelta(hours=47, minutes=59)
    )

    assert partida.open_slots() == []
    assert otra.slots_claimable_at(fin + timedelta(hours=48))
    assert not otra.slots_claimable_at(fin + timedelta(hours=48, seconds=1))
    with pytest.raises(SlotClaimWindowClosedViolation):
        otra.claim_slot(
            hueco_otra.participant_id,
            UserId(uuid4()),
            ENLACE,
            fin + timedelta(hours=48, seconds=1),
        )


def test_no_claim_deadline_while_not_completed():
    """Given: en juego, sin terminar / Then: sin plazo de ocupar (se puede siempre)."""
    partida, _hueco = _partida()
    _empezada(partida)

    assert partida.slot_claim_deadline is None


def test_claim_cancelled_slot_is_closed():
    """
    Given: la partida cancelada
    When: Juan intenta ocupar su hueco
    Then: SlotClaimWindowClosedViolation (H7)
    """
    partida, hueco = _partida()
    partida.cancel()

    assert not partida.slots_claimable_at(ahora_utc_sin_zona())
    with pytest.raises(SlotClaimWindowClosedViolation):
        partida.claim_slot(hueco.participant_id, UserId(uuid4()), ENLACE, ahora_utc_sin_zona())


def test_claim_taken_normal_or_missing_slot_is_not_available():
    """
    Given: un hueco ya ocupado, un invitado normal y un id que no está
    When: alguien intenta ocuparlos
    Then: SlotNotAvailableViolation en los tres (H8)
    """
    partida, hueco = _partida()
    normal = QuickMatchParticipant.for_guest("Ana", "Gil")
    partida.add_participant(normal)
    partida.claim_slot(hueco.participant_id, UserId(uuid4()), ENLACE, ahora_utc_sin_zona())

    for pid in (hueco.participant_id, normal.participant_id, ParticipantId.generate()):
        with pytest.raises(SlotNotAvailableViolation):
            partida.claim_slot(pid, UserId(uuid4()), ENLACE, ahora_utc_sin_zona())


def test_participant_cannot_claim_another_slot():
    """
    Given: el creador, que ya juega
    When: intenta ocupar el hueco de Juan
    Then: DuplicateParticipantViolation (H9)
    """
    partida, hueco = _partida()

    with pytest.raises(DuplicateParticipantViolation):
        partida.claim_slot(hueco.participant_id, partida.creator_id, ENLACE, ahora_utc_sin_zona())


def test_release_restores_guest_and_marks_claimer_removed():
    """
    Given: Juan en el hueco, anotando, con la partida terminada en su papelera y fuera
           de sus estadísticas
    When: el creador libera el hueco
    Then: vuelve «Juan Pérez» con su id, su barra y su índice fijado; Juan ya no anota,
          sus marcas se van y queda quitado por el creador (H10)
    """
    partida, hueco = _partida()
    _empezada(partida)
    juan = UserId(uuid4())
    yo = ParticipantId(juan.value)
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())
    partida.complete()
    partida.hide_for(yo)
    partida.exclude_from_stats_for(yo)

    liberado = partida.release_slot(yo, ahora_utc_sin_zona())

    assert liberado == juan
    de_nuevo = partida.find_participant(hueco.participant_id)
    assert de_nuevo is not None and de_nuevo.is_open_slot
    assert (de_nuevo.first_name, de_nuevo.last_name, de_nuevo.handicap) == ("Juan", "Pérez", 18.4)
    assert de_nuevo.tee_color == TeeColor.YELLOW and de_nuevo.joined_via_link_id is None
    assert de_nuevo.handicap_frozen and de_nuevo.starting_handicap == 18.4
    assert not partida.is_participant(yo)
    assert not partida.is_scorer(yo)
    assert not partida.is_hidden_for(yo) and not partida.is_stats_excluded_for(yo)
    assert partida.was_removed_by_creator(yo)


def test_release_pending_slot_restores_guest_handicap():
    """
    Given: Juan en el hueco sin empezar
    When: el creador lo libera
    Then: vuelve el invitado con su hándicap, sin fijar (H10)
    """
    partida, hueco = _partida()
    juan = UserId(uuid4())
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    partida.release_slot(ParticipantId(juan.value), ahora_utc_sin_zona())

    de_nuevo = partida.find_participant(hueco.participant_id)
    assert de_nuevo is not None and de_nuevo.effective_handicap(None) == 18.4
    assert not de_nuevo.handicap_frozen


def test_release_participant_without_claimed_slot_is_rejected():
    """
    Given: el creador y un hueco sin ocupar
    When: se intenta liberar a cualquiera de los dos
    Then: SlotNotClaimedViolation (H11)
    """
    partida, hueco = _partida()

    for pid in (partida.creator_participant_id, hueco.participant_id):
        with pytest.raises(SlotNotClaimedViolation):
            partida.release_slot(pid, ahora_utc_sin_zona())


def test_release_after_window_is_rejected():
    """
    Given: Juan en el hueco de una partida terminada hace más de 48 h (aún reabrible)
    When: el creador lo libera
    Then: SlotClaimWindowClosedViolation (H12)
    """
    partida, hueco = _partida()
    _empezada(partida)
    juan = UserId(uuid4())
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())
    fin = ahora_utc_sin_zona()
    partida.complete(fin)

    with pytest.raises(SlotClaimWindowClosedViolation):
        partida.release_slot(ParticipantId(juan.value), fin + timedelta(hours=48, seconds=1))


def test_claimed_slot_on_guest_is_rejected():
    """
    Given: un invitado
    When: lleva la marca de haber ocupado un hueco
    Then: ValueError: solo una cuenta ocupa un hueco (H2)
    """
    from src.modules.quick_match.domain.value_objects.quick_match_participant import ClaimedSlot

    with pytest.raises(ValueError):
        QuickMatchParticipant(
            participant_id=ParticipantId.generate(),
            user_id=None,
            first_name="Ana",
            last_name="Gil",
            handicap=None,
            claimed_slot=ClaimedSlot(ParticipantId.generate(), "Ana", "Gil"),
        )


# === Decisiones del 10 dic (tarde): respaldo del hándicap, salir del hueco, solo nombre ===


def test_claimed_without_account_handicap_falls_back_to_slot_handicap():
    """
    Given: Juan ocupa el hueco (18.4) sin empezar
    When: su cuenta no tiene hándicap; luego, sí (9.1); luego el creador le pone 12
    Then: 18.4 de respaldo; 9.1 con el suyo; 12 con el del creador (D1)
    """
    partida, hueco = _partida()
    juan = UserId(uuid4())
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())
    yo = ParticipantId(juan.value)

    sin_el_suyo = partida.find_participant(yo).effective_handicap(None)
    con_el_suyo = partida.find_participant(yo).effective_handicap(9.1)
    partida.set_participant_handicap(yo, 12.0)

    assert (sin_el_suyo, con_el_suyo) == (18.4, 9.1)
    assert partida.find_participant(yo).effective_handicap(None) == 12.0


def test_start_freezes_slot_handicap_when_account_has_none():
    """
    Given: Juan en el hueco (18.4), su cuenta sin hándicap
    When: el creador empieza la partida
    Then: Juan juega con 18.4, fijado (D1)
    """
    partida, hueco = _partida()
    juan = UserId(uuid4())
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    partida.start([partida.creator_participant_id])
    partida.freeze_handicaps({juan: None})

    yo = partida.find_participant(ParticipantId(juan.value))
    assert yo.handicap_frozen and yo.starting_handicap == 18.4


def test_leaving_a_claimed_slot_brings_the_slot_back_unmarked():
    """
    Given: Juan en el hueco, sin empezar
    When: se va él solo
    Then: vuelve el hueco libre de Juan; él no queda quitado (puede volver) (D3)
    """
    partida, hueco = _partida()
    juan = UserId(uuid4())
    yo = ParticipantId(juan.value)
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    partida.remove_participant(yo)

    assert partida.open_slots() == [hueco]
    assert partida.find_participant(hueco.participant_id).handicap == 18.4
    assert not partida.is_participant(yo)
    assert not partida.was_removed_by_creator(yo)
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())
    assert partida.is_participant(yo)


def test_creator_removing_a_claimed_slot_brings_it_back_and_marks_him():
    """
    Given: Juan en el hueco, sin empezar
    When: el creador le quita con el botón de siempre
    Then: vuelve el hueco libre y Juan queda quitado por el creador (D3)
    """
    partida, hueco = _partida()
    juan = UserId(uuid4())
    yo = ParticipantId(juan.value)
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    partida.remove_participant(yo, by_creator=True)

    assert partida.open_slots() == [hueco]
    assert partida.was_removed_by_creator(yo)


def test_removing_the_open_slot_itself_takes_it_away():
    """
    Given: el hueco de Juan sin ocupar
    When: el creador lo quita
    Then: el hueco desaparece, como un invitado (D3)
    """
    partida, hueco = _partida()

    partida.remove_participant(hueco.participant_id, by_creator=True)

    assert partida.open_slots() == [] and len(partida.participants) == 1


def test_reserved_slot_needs_only_first_name_but_plain_guest_needs_both():
    """
    Given: un hueco y un invitado de los de siempre, los dos sin apellido
    When: se crean
    Then: el hueco vale y se llama «Juan»; el invitado, ValueError (D5)
    """
    hueco = QuickMatchParticipant.for_guest("Juan", None, reserved_for_link=True)
    en_blanco = QuickMatchParticipant.for_guest("Juan", "   ", reserved_for_link=True)

    assert hueco.last_name is None and hueco.guest_name == "Juan"
    assert en_blanco.last_name is None
    assert QuickMatchParticipant.for_guest("Ana", "Gil").guest_name == "Ana Gil"
    with pytest.raises(ValueError):
        QuickMatchParticipant.for_guest("Ana", None)


def test_slot_with_first_name_only_round_trips_through_claim_and_release():
    """
    Given: el hueco «Juan», sin apellido
    When: lo ocupa una cuenta y el creador lo libera
    Then: el hueco ocupado se llama «Juan» y vuelve igual (D5)
    """
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=UserId(uuid4()),
        golf_course_id=GolfCourseId(uuid4()),
        scoring_format=ScoringFormat.STABLEFORD,
    )
    hueco = QuickMatchParticipant.for_guest("Juan", None, reserved_for_link=True)
    partida.add_participant(hueco)
    juan = UserId(uuid4())
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    ocupado = partida.find_participant(ParticipantId(juan.value))
    partida.release_slot(ParticipantId(juan.value), ahora_utc_sin_zona())

    assert ocupado.claimed_slot.name == "Juan"
    de_nuevo = partida.find_participant(hueco.participant_id)
    assert (de_nuevo.first_name, de_nuevo.last_name, de_nuevo.guest_name) == ("Juan", None, "Juan")


def test_claim_completed_match_does_not_make_him_a_scorer():
    """
    Given: la partida terminada, con el creador de anotador
    When: Juan ocupa su hueco
    Then: no pasa a anotar: el reparto de una cerrada no cambia (H13)
    """
    partida, hueco = _partida()
    _empezada(partida)
    partida.complete()
    juan = UserId(uuid4())

    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    assert partida.scorer_ids == [partida.creator_participant_id]


def test_reopening_makes_who_claimed_a_finished_slot_a_scorer():
    """
    Given: Juan ocupó el hueco de una terminada (no anota)
    When: el creador la reabre
    Then: Juan pasa a anotar, como quien ocupa en juego (H13)
    """
    partida, hueco = _partida()
    _empezada(partida)
    partida.complete()
    juan = UserId(uuid4())
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    partida.reopen(ahora_utc_sin_zona())

    assert partida.scorer_ids == [partida.creator_participant_id, ParticipantId(juan.value)]


def test_reopening_does_not_repeat_who_already_scored():
    """
    Given: Juan ocupó el hueco en juego (anota) y la partida se terminó
    When: se reabre
    Then: sigue una sola vez entre los anotadores (H13)
    """
    partida, hueco = _partida()
    _empezada(partida)
    juan = UserId(uuid4())
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())
    partida.complete()

    partida.reopen(ahora_utc_sin_zona())

    assert partida.scorer_ids == [partida.creator_participant_id, ParticipantId(juan.value)]


def test_claimed_slot_ids_are_who_claimed_one():
    """
    Given: el creador, un hueco libre y otro ocupado por Juan
    When: se pide quiénes ocuparon un hueco
    Then: solo Juan (se anota solo a sí mismo, ADR-066)
    """
    partida, hueco = _partida()
    otro = QuickMatchParticipant.for_guest("Luis", None, reserved_for_link=True)
    partida.add_participant(otro)
    juan = UserId(uuid4())
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    assert partida.claimed_slot_ids() == [ParticipantId(juan.value)]


def test_no_claim_deadline_without_slots():
    """
    Given una partida terminada sin huecos (ni libres ni ocupados)
    Then sin plazo de ocupar: no hay nada que ocupar ni liberar
    """
    partida, hueco = _partida()
    partida.remove_participant(hueco.participant_id)
    _empezada(partida)
    partida.complete(ahora_utc_sin_zona())

    assert partida.open_slots() == [] and partida.claimed_slot_ids() == []
    assert partida.slot_claim_deadline is None


def test_claim_deadline_while_a_claimed_slot_can_be_released():
    """Given terminada con el hueco ya ocupado (solo liberable) / Then sí hay plazo."""
    partida, hueco = _partida()
    _empezada(partida)
    partida.claim_slot(hueco.participant_id, UserId(uuid4()), ENLACE, ahora_utc_sin_zona())
    fin = ahora_utc_sin_zona()
    partida.complete(fin)

    assert partida.open_slots() == []
    assert partida.slot_claim_deadline == fin + timedelta(hours=48)


def test_start_after_claim_makes_claimer_scorer_once():
    """
    H14. Given la partida sin empezar en la que Juan ya ocupó el hueco con su enlace
    When: el creador la empieza sin contar a Juan entre los anotadores (o contándole)
    Then: Juan anota lo suyo, como si hubiera entrado con la partida en juego, una sola vez
    """
    for le_cuenta in (False, True):
        partida, hueco = _partida()
        juan = UserId(uuid4())
        partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())
        suyo = ParticipantId(juan.value)
        anotadores = [partida.creator_participant_id, *([suyo] if le_cuenta else [])]

        partida.start(anotadores)

        assert partida.scorer_ids == [partida.creator_participant_id, suyo]
        assert partida.is_scorer(suyo)


def _ocupa(partida: QuickMatch, hueco: QuickMatchParticipant) -> ParticipantId:
    quien = UserId(uuid4())
    partida.claim_slot(hueco.participant_id, quien, uuid4(), ahora_utc_sin_zona())
    return ParticipantId(quien.value)


def _otro_hueco(
    partida: QuickMatch, nombre: str, team: str | None = None, *, reservado: bool = True
) -> QuickMatchParticipant:
    hueco = QuickMatchParticipant.for_guest(
        nombre,
        "Pérez",
        handicap=10.0,
        tee_color=TeeColor.YELLOW,
        tee_gender=Gender.MALE,
        reserved_for_link=reservado,
        team=team,
    )
    partida.add_participant(hueco)
    return hueco


def test_start_full_with_three_claimers_caps_scorers_at_max():
    """
    H15. Given la partida llena: el creador y 3 huecos que ocuparon con su enlace antes de
    empezar
    When: el creador la empieza contando solo consigo
    Then: 4 anotadores (él y los 3), no más; sumar a los que ocuparon nunca pasa de
          MAX_SCORERS
    """
    partida, hueco = _partida()
    huecos = [hueco, _otro_hueco(partida, "Luis"), _otro_hueco(partida, "Rafa")]
    ocuparon = [_ocupa(partida, h) for h in huecos]

    partida.start([partida.creator_participant_id])

    assert partida.scorer_ids == [partida.creator_participant_id, *ocuparon]
    assert len(partida.scorer_ids) == MAX_SCORERS
    de_mas = [ParticipantId(uuid4()) for _ in range(MAX_SCORERS)]
    assert partida._suma_a_los_que_ocuparon(de_mas) == de_mas


def test_start_after_claimer_left_or_released_is_not_scorer():
    """
    H16. Given Juan ocupó el hueco antes de empezar y luego salió (el creador le liberó, o
    se fue él)
    When: el creador la empieza contando solo consigo
    Then: Juan no queda de anotador: solo el creador
    """
    for por_el_creador in (True, False):
        partida, hueco = _partida()
        juan = _ocupa(partida, hueco)
        if por_el_creador:
            partida.release_slot(juan, ahora_utc_sin_zona())
        else:
            partida.remove_participant(juan)

        partida.start([partida.creator_participant_id])

        assert partida.scorer_ids == [partida.creator_participant_id]


@pytest.mark.parametrize("formato", ["FOURBALL", "FOURSOMES"])
def test_start_pairs_with_early_claimer_scores_only_himself(formato):
    """
    H17. Given una por parejas (fourball, foursomes) con un hueco que Juan ocupó con su
    enlace antes de empezar
    When: el creador la empieza contando solo consigo
    Then: Juan anota y se anota solo a sí mismo; el creador cubre al resto
    """
    from src.modules.quick_match.domain.services.scoring_coverage_service import (
        ScoringCoverageService,
    )
    from src.shared.domain.value_objects.match_format import MatchFormat

    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=UserId(uuid4()),
        golf_course_id=GolfCourseId(uuid4()),
        match_format=MatchFormat(formato),
    )
    creador = partida.creator_participant_id
    partida.assign_team(creador, "A")
    hueco = _otro_hueco(partida, "Juan", team="A")
    for nombre in ("Luis", "Rafa"):
        _otro_hueco(partida, nombre, team="B", reservado=False)
    juan = _ocupa(partida, hueco)
    if juan in partida.participants_without_team():
        partida.assign_team(juan, "A")

    partida.start([creador])

    reparto = ScoringCoverageService().compute_assignments(
        participants=partida.participants,
        scorer_ids=partida.active_scorer_ids(),
        creator_participant_id=creador,
        match_format=partida.match_format,
        self_scorers=partida.claimed_slot_ids(),
    )
    resto = {p.participant_id for p in partida.participants} - {juan}
    assert partida.is_scorer(juan)
    assert reparto[juan] == [juan]
    assert set(reparto[creador]) == resto


def test_release_then_reclaim_marks_and_clears_released_slot():
    """
    H18. Given la partida en juego con el hueco que ocupó Juan
    When: el creador le libera, y después lo ocupa Bea
    Then: el hueco libre lleva la marca de liberado (quién y cuándo); al ocuparlo, se va
    """
    partida, hueco = _partida()
    _empezada(partida)
    juan = _ocupa(partida, hueco)
    ahora = ahora_utc_sin_zona()

    partida.release_slot(juan, ahora)
    libre = partida.find_participant(hueco.participant_id)
    bea = _ocupa(partida, hueco)

    assert libre is not None and libre.is_open_slot
    assert libre.released_claim is not None
    assert (libre.released_claim.user_id.value, libre.released_claim.released_at) == (
        juan.value,
        ahora,
    )
    assert partida.find_participant(bea).released_claim is None


def test_released_slot_ids_within_claim_window_only():
    """
    H19. Given el hueco que el creador liberó de Juan (en juego), y otro hueco sin liberar
    When: se mira en juego, terminada dentro y fuera de las 48 h, y cancelada
    Then: el liberado, solo mientras se puede volver a ocupar (en juego y dentro de plazo);
          fuera de plazo o cancelada, ninguno; el sin liberar, nunca
    """

    def con_liberado() -> tuple[QuickMatch, QuickMatchParticipant]:
        partida, hueco = _partida()
        _otro_hueco(partida, "Luis")
        _empezada(partida)
        partida.release_slot(_ocupa(partida, hueco), ahora_utc_sin_zona())
        return partida, hueco

    en_juego, hueco = con_liberado()
    terminada, el_de_la_terminada = con_liberado()
    fin = ahora_utc_sin_zona()
    terminada.complete(fin)
    cancelada, _ = con_liberado()
    cancelada.cancel()
    luis = next(p for p in en_juego.participants if p.first_name == "Luis")

    assert en_juego.released_slot_ids(fin) == {hueco.participant_id}
    assert terminada.released_slot_ids(fin + timedelta(hours=48)) == {
        el_de_la_terminada.participant_id
    }
    assert terminada.released_slot_ids(fin + timedelta(hours=48, seconds=1)) == set()
    assert cancelada.released_slot_ids(fin) == set()
    assert luis.is_open_slot and not luis.quedo_libre_tras_ocuparse
    # Solo un hueco libre: con la marca y sin ser hueco libre, no (a mano: el dominio la
    # borra al ocuparlo)
    libre = en_juego.find_participant(hueco.participant_id)
    no_hueco = replace(libre, reserved_for_link=False)
    assert libre.quedo_libre_tras_ocuparse and not no_hueco.quedo_libre_tras_ocuparse


def test_remove_or_leave_claimed_slot_marks_freed_not_released_claim():
    """
    H20. Given la partida sin empezar con el hueco que ocupó Juan
    When: el creador le quita (o se va él)
    Then: el hueco libre lleva la marca de libre tras ocuparse (otro enlace), pero no la de
          «Liberar» (`released_claim`): lo de anotar sin cobertura sigue igual
    """
    for por_el_creador in (True, False):
        partida, hueco = _partida()
        juan = _ocupa(partida, hueco)

        partida.remove_participant(juan, by_creator=por_el_creador)

        libre = partida.find_participant(hueco.participant_id)
        assert libre is not None and libre.quedo_libre_tras_ocuparse
        assert libre.freed_after_claim and libre.released_claim is None
        assert partida.released_slot_ids(ahora_utc_sin_zona()) == {hueco.participant_id}
        otra = _ocupa(partida, hueco)
        assert partida.find_participant(otra).freed_after_claim is False
