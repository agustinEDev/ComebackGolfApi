"""
Los nombres que se escriben a mano se limpian igual al guardarse: el del torneo, el de la
partida rápida y los de sus invitados y huecos (pasada en el Kind, 11 dic 2026).
"""

import pytest

from src.modules.competition.domain.value_objects.competition_name import CompetitionName
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    ClaimedSlot,
    QuickMatchParticipant,
)
from src.shared.domain.services.texto_limpio import limpia_texto

CASOS = [
    ("<script>alert(1)</script>Juan", "alert(1)Juan"),
    ('"><img src=x onerror=alert(1)>Ana', '">Ana'),
    ("  Copa   de\u200b Invierno ", "Copa de Invierno"),
    ("Hcp < 10", "Hcp < 10"),
    ("<b>Pérez</b>", "Pérez"),
    ("Copa <img src=x onerror=1", "Copa img src=x onerror=1"),
]


@pytest.mark.parametrize(("escrito", "limpio"), CASOS)
def test_clean_text_is_the_tournament_name_rule(escrito, limpio):
    """Given un texto con etiquetas, invisibles o espacios / When se limpia / Then sin ellos."""
    assert limpia_texto(escrito) == limpio


def test_tournament_name_uses_the_same_rule():
    """Given el nombre de un torneo con etiquetas / When se crea / Then la misma limpieza."""
    assert CompetitionName("<b>Copa</b> de <i>Invierno</i>").value == "Copa de Invierno"


@pytest.mark.parametrize(("escrito", "limpio"), CASOS)
def test_quick_match_name_is_cleaned(escrito, limpio):
    """Given el nombre de una partida rápida / When se valida / Then la misma limpieza."""
    assert QuickMatch._validate_name(escrito) == limpio


def test_quick_match_name_only_tags_is_no_name():
    """Given un nombre que solo son etiquetas / When se valida / Then sin nombre (None)."""
    assert QuickMatch._validate_name("<b></b>  ") is None


def _invitado(nombre, apellido, hueco=False):
    return QuickMatchParticipant(
        participant_id=ParticipantId.generate(),
        user_id=None,
        first_name=nombre,
        last_name=apellido,
        handicap=None,
        reserved_for_link=hueco,
    )


def test_guest_and_slot_names_are_cleaned():
    """Given un invitado y un hueco con HTML / When se crean / Then sus nombres limpios."""
    invitado = _invitado("<script>x</script>Juan", '"><img src=x>Pérez')
    hueco = _invitado(" <b>Ana</b> ", None, hueco=True)

    assert (invitado.first_name, invitado.last_name) == ("xJuan", '">Pérez')
    assert (hueco.first_name, hueco.last_name, hueco.guest_name) == ("Ana", None, "Ana")


def test_guest_whose_name_is_only_tags_is_invalid():
    """Given un invitado cuyo nombre son solo etiquetas / When se crea / Then no vale."""
    with pytest.raises(ValueError):
        _invitado("<b></b>", "Pérez")


@pytest.mark.parametrize(
    ("apellido", "corto"),
    [("<b>Pérez</b>", "Juan P."), ("<3 Pérez", "Juan P."), ("<3", "Juan"), ("pérez", "Juan p.")],
)
def test_short_name_initial_is_a_letter_or_nothing(apellido, corto):
    """
    Given un hueco con apellido raro
    When: su nombre corto («Juan P.»)
    Then: la inicial es su primera letra; si no tiene ninguna, sin inicial (nunca «<.»)
    """
    assert _invitado("Juan", apellido, hueco=True).short_guest_name == corto


def test_claimed_slot_name_is_cleaned():
    """Given el hueco ocupado con HTML / When se guarda / Then su nombre limpio."""
    hueco = ClaimedSlot(slot_id=ParticipantId.generate(), first_name="<i>Ana</i>", last_name=None)

    assert hueco.name == "Ana"
