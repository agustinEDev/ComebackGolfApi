"""El plazo de una franja de stroke play: acaba el día siguiente, a la hora del campo."""

from datetime import UTC, date, datetime, timedelta

import pytest

from src.modules.competition.domain.policies.cierre_de_la_franja import (
    descansa,
    ha_vencido,
    se_cierra_el,
)

JORNADA = date(2026, 12, 24)


def test_it_closes_when_the_next_day_ends_at_the_course():
    # La Toja en invierno va una hora por delante de UTC
    assert se_cierra_el(JORNADA, "Europe/Madrid").astimezone(UTC) == datetime(
        2026, 12, 25, 23, 0, tzinfo=UTC
    )


def test_the_course_clock_and_not_the_server_one():
    # En Canarias la misma jornada acaba una hora después
    assert se_cierra_el(JORNADA, "Atlantic/Canary").astimezone(UTC) == datetime(
        2026, 12, 26, 0, 0, tzinfo=UTC
    )


@pytest.mark.parametrize("zona", [None, "Marte/Olympus"])
def test_without_a_known_zone_it_is_utc(zona):
    assert se_cierra_el(JORNADA, zona) == datetime(2026, 12, 26, 0, 0, tzinfo=UTC)


def test_summer_time_is_the_one_of_the_closing_day():
    # El cambio de hora cae entre la jornada y el cierre: manda la del cierre
    assert se_cierra_el(date(2026, 10, 24), "Europe/Madrid").astimezone(UTC) == datetime(
        2026, 10, 25, 23, 0, tzinfo=UTC
    )


@pytest.mark.parametrize(
    "ahora,vencida",
    [
        (datetime(2026, 12, 25, 22, 59, 59, tzinfo=UTC), False),
        (datetime(2026, 12, 25, 23, 0, tzinfo=UTC), True),
        (datetime(2026, 12, 24, 23, 30, tzinfo=UTC), False),
        (datetime(2026, 12, 28, 9, 0, tzinfo=UTC), True),
    ],
)
def test_due_from_midnight_sharp(ahora, vencida):
    assert ha_vencido(JORNADA, "Europe/Madrid", ahora) is vencida


def test_a_clock_without_zone_is_read_as_utc():
    # Así guarda la base de datos sus instantes
    justo = datetime(2026, 12, 25, 23, 0)
    assert ha_vencido(JORNADA, "Europe/Madrid", justo) is True
    assert ha_vencido(JORNADA, "Europe/Madrid", justo - timedelta(seconds=1)) is False


TOCADA = datetime(2026, 12, 27, 10, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "ahora,en_paz",
    [
        (TOCADA, True),
        (TOCADA + timedelta(hours=23, minutes=59, seconds=59), True),
        (TOCADA + timedelta(hours=24), False),
        (TOCADA + timedelta(days=3), False),
    ],
)
def test_a_group_touched_less_than_a_day_ago_rests(ahora, en_paz):
    assert descansa(TOCADA, ahora) is en_paz


def test_a_group_never_saved_does_not_rest():
    assert descansa(None, TOCADA) is False


def test_resting_reads_clocks_without_zone_as_utc():
    sin_zona = TOCADA.replace(tzinfo=None)
    assert descansa(sin_zona, TOCADA + timedelta(hours=1)) is True
    assert descansa(TOCADA, sin_zona + timedelta(hours=24)) is False
