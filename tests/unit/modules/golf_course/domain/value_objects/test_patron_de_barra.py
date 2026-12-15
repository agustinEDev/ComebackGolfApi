"""La barra de la API en un solo sitio (ADR-067): color y género van juntos."""

import re

import pytest

from src.modules.golf_course.domain.value_objects.patron_de_barra import (
    TEE_COLOR_PATTERN,
    TEE_GENDER_PATTERN,
    require_tee_pair,
)


@pytest.mark.parametrize("barra", [(None, None), ("WHITE", "MALE")])
def test_both_or_none_are_valid(barra):
    """Given los dos o ninguno / When se valida / Then vale."""
    require_tee_pair(*barra)


@pytest.mark.parametrize("barra", [("WHITE", None), (None, "MALE")])
def test_half_a_tee_is_refused(barra):
    """Given solo el color o solo el género / When se valida / Then ValueError."""
    with pytest.raises(ValueError, match="together"):
        require_tee_pair(*barra)


def test_the_patterns_come_from_the_enum():
    """Given los patrones / When se miran / Then un color del enum sí y uno inventado no."""
    assert re.match(TEE_COLOR_PATTERN, "YELLOW") and not re.match(TEE_COLOR_PATTERN, "PURPLE")
    assert re.match(TEE_GENDER_PATTERN, "FEMALE") and not re.match(TEE_GENDER_PATTERN, "X")
