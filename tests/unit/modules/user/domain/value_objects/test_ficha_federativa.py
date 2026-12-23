"""La licencia federativa: forma y normalización (23 dic 2026)."""

import pytest

from src.modules.user.domain.value_objects.ficha_federativa import (
    LicenciaFederativaNoValidaError,
    normalizar_licencia,
)


def test_normalizar_licencia_valida_sale_en_mayusculas_y_sin_espacios():
    """Given una licencia en minúsculas con espacios, When se normaliza, Then queda como la de la RFEG."""
    assert normalizar_licencia("  gc01234567 ") == "GC01234567"


@pytest.mark.parametrize(
    "licencia",
    ["", "   ", "GC123", "GC0123-4567", "GC 01234567", "A" * 21, "GC01234567; DROP", "ñC01234567"],
)
def test_normalizar_licencia_sin_forma_se_rechaza(licencia):
    """Given algo que no son de 6 a 20 letras o cifras, When se normaliza, Then se rechaza."""
    with pytest.raises(LicenciaFederativaNoValidaError):
        normalizar_licencia(licencia)


def test_normalizar_licencia_none_se_rechaza():
    """Given None, When se normaliza, Then se rechaza sin romper."""
    with pytest.raises(LicenciaFederativaNoValidaError):
        normalizar_licencia(None)
