"""
Los TypeDecorators de las preferencias (ADR-064): del dominio a la columna y vuelta.
Lo que no se entiende al leer (una zona que una versión de tzdata quitara) se lee como
None: leer la cuenta (entrar, la sesión) no puede fallar por eso.
"""

import pytest

from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.time_zone import TimeZone
from src.modules.user.infrastructure.persistence.sqlalchemy.mappers import (
    LanguageDecorator,
    TimeZoneDecorator,
)


@pytest.mark.parametrize(
    ("tipo", "valor", "columna"),
    [
        (LanguageDecorator(), Language.EN, "en"),
        (LanguageDecorator(), None, None),
        (TimeZoneDecorator(), TimeZone("America/Mexico_City"), "America/Mexico_City"),
        (TimeZoneDecorator(), None, None),
    ],
)
def test_decorator_round_trip_keeps_the_value(tipo, valor, columna):
    """Given un valor / When se guarda y se lee / Then el mismo, y NULL como None."""
    assert tipo.process_bind_param(valor, None) == columna
    assert tipo.process_result_value(columna, None) == valor


@pytest.mark.parametrize(
    ("tipo", "columna"), [(LanguageDecorator(), "fr"), (TimeZoneDecorator(), "Europe/Atlantis")]
)
def test_decorator_unknown_stored_value_reads_as_none(tipo, columna):
    """Given una columna con algo que ya no se conoce / When se lee / Then None, sin fallar."""
    assert tipo.process_result_value(columna, None) is None
