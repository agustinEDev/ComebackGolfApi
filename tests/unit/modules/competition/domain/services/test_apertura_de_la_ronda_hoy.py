"""
Cuándo abre una ronda y si hoy ya está abierta (ADR-063, caso 12 de la tabla).

La regla que ya usaba la agenda (#551, BE #305), ahora en el dominio: una sesión de
Ryder abre a la hora de su franja (6/12/18 en la hora del campo); una franja de stroke
play con hoja de salidas, a su primera salida. «Abierta hoy»: es hoy en la zona del
CAMPO y ya ha pasado esa hora.
"""

from datetime import UTC, date, datetime, time

import pytest

from src.modules.competition.domain.services.scoring_opening_service import (
    ScoringOpeningService,
)
from src.modules.competition.domain.value_objects.hoja_de_salidas import HojaDeSalidas
from src.modules.competition.domain.value_objects.session_type import SessionType

MADRID = "Europe/Madrid"
CANARIAS = "Atlantic/Canary"
DIA = date(2026, 12, 5)
HOJA = HojaDeSalidas(time(9, 10), time(10, 10), 7, 4)


def test_opens_at_for_round_without_tee_sheet_uses_session_hour():
    """
    Given: Una sesión de tarde sin hoja de salidas en Madrid
    When: Se pide su apertura
    Then: Las 12:00 de Madrid
    """
    abre = ScoringOpeningService.opens_at_for_round(DIA, SessionType.AFTERNOON, None, MADRID)

    assert abre == datetime(2026, 12, 5, 11, 0, tzinfo=UTC)


def test_opens_at_for_round_with_tee_sheet_uses_first_tee_time():
    """
    Given: Una franja de mañana con la primera salida a las 9:10 en Madrid
    When: Se pide su apertura
    Then: Las 9:10 de Madrid, no las 6:00
    """
    abre = ScoringOpeningService.opens_at_for_round(DIA, SessionType.MORNING, HOJA, MADRID)

    assert abre == datetime(2026, 12, 5, 8, 10, tzinfo=UTC)


def test_opens_at_for_round_without_zone_is_none():
    """
    Given: Una franja con hoja pero el campo sin zona
    When: Se pide su apertura
    Then: None: no se abre sola
    """
    assert ScoringOpeningService.opens_at_for_round(DIA, SessionType.MORNING, HOJA, None) is None


@pytest.mark.parametrize(
    ("ahora", "abierta"),
    [
        # 5:59 en Madrid: aún no
        (datetime(2026, 12, 5, 4, 59, tzinfo=UTC), False),
        # 6:00 en Madrid: ya
        (datetime(2026, 12, 5, 5, 0, tzinfo=UTC), True),
        # 23:30 en Madrid, el mismo día: sigue
        (datetime(2026, 12, 5, 22, 30, tzinfo=UTC), True),
        # 00:30 del día siguiente en Madrid (aún día 5 en UTC): ya no es hoy
        (datetime(2026, 12, 5, 23, 30, tzinfo=UTC), False),
        # El día anterior
        (datetime(2026, 12, 4, 12, 0, tzinfo=UTC), False),
    ],
)
def test_is_open_today_needs_today_in_course_zone_and_past_opening(ahora, abierta):
    """
    Given: Una sesión de mañana del día 5 en Madrid
    When: Se mira a distintas horas
    Then: Abierta solo el día 5 de Madrid a partir de las 6:00
    """
    assert (
        ScoringOpeningService.is_open_today(DIA, SessionType.MORNING, None, MADRID, ahora)
        is abierta
    )


def test_is_open_today_uses_the_course_zone_not_madrid():
    """
    Given: Una sesión de mañana en Canarias (una hora menos que Madrid)
    When: Son las 6:30 en Madrid (5:30 en Canarias)
    Then: Aún no está abierta
    """
    ahora = datetime(2026, 12, 5, 5, 30, tzinfo=UTC)

    assert not ScoringOpeningService.is_open_today(DIA, SessionType.MORNING, None, CANARIAS, ahora)


def test_is_open_today_without_zone_is_false():
    """
    Given: Un campo sin zona
    When: Se mira
    Then: No está abierta (no se sabe cuándo abre)
    """
    ahora = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)

    assert not ScoringOpeningService.is_open_today(DIA, SessionType.MORNING, None, None, ahora)
