"""
La regla pura de la cola sin cobertura contra un hueco que cambia de manos (ADR-066).

| Caso | Golpe                                                        | Vale |
|------|--------------------------------------------------------------|------|
| T1   | dentro del tramo, hoyo <= último + 1, recibido a tiempo       | sí   |
| T2   | hoyo = último + 2                                             | no   |
| T3   | recibido a las 6 h justas / 6 h + 1 s                         | sí / no |
| T4   | antes de empezar la partida / justo al empezar               | no / sí |
| T5   | `desde` excluido / incluido, en el instante de `desde`        | no / sí |
| T6   | sin `hasta`, sin `ultimo_hoyo` o sin inicio (datos de antes)  | no   |
| T7   | con zona horaria: se compara en UTC                           | sí   |
"""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from src.modules.quick_match.domain.services.cola_sin_cobertura import (
    MARGEN_DE_LA_COLA,
    TramoDelHueco,
)

EMPIEZA = datetime(2026, 12, 12, 9, 0)
CAMBIO = datetime(2026, 12, 12, 11, 0)
ANTES = CAMBIO - timedelta(minutes=10)


def _tramo(**kw) -> TramoDelHueco:
    datos = {"hasta": CAMBIO, "ultimo_hoyo": 3}
    datos.update(kw)
    return TramoDelHueco(**datos)


def test_t1_t2_the_hole_can_be_at_most_one_after_the_last():
    """T1, T2. Given el último hoyo anotado en el cambio, el 3 / Then el 4 sí; el 5, no."""
    tramo = _tramo()

    assert tramo.admite(ANTES, 4, EMPIEZA, CAMBIO + timedelta(minutes=1))
    assert not tramo.admite(ANTES, 5, EMPIEZA, CAMBIO + timedelta(minutes=1))


@pytest.mark.parametrize(
    ("tras", "vale"), [(MARGEN_DE_LA_COLA, True), (MARGEN_DE_LA_COLA + timedelta(seconds=1), False)]
)
def test_t3_the_queue_margin(tras, vale):
    """T3. Given recibido a las 6 h del cambio, o 6 h + 1 s / Then vale, o no."""
    assert timedelta(hours=6) == MARGEN_DE_LA_COLA
    assert _tramo().admite(ANTES, 1, EMPIEZA, CAMBIO + tras) is vale


def test_t4_not_before_the_match_started():
    """T4. Given anotado antes de empezar, o justo al empezar / Then no, o sí."""
    tramo = _tramo()

    assert not tramo.admite(EMPIEZA - timedelta(seconds=1), 1, EMPIEZA, CAMBIO)
    assert tramo.admite(EMPIEZA, 1, EMPIEZA, CAMBIO)


def test_t5_desde_excluded_or_included():
    """T5. Given anotado justo en `desde` / Then excluido, no; incluido, sí; antes, nunca."""
    desde = CAMBIO - timedelta(hours=1)

    assert not _tramo(desde=desde).admite(desde, 1, EMPIEZA, CAMBIO)
    assert _tramo(desde=desde).admite(desde + timedelta(microseconds=1), 1, EMPIEZA, CAMBIO)
    assert _tramo(desde=desde, desde_incluido=True).admite(desde, 1, EMPIEZA, CAMBIO)
    assert not _tramo(desde=desde, desde_incluido=True).admite(
        desde - timedelta(microseconds=1), 1, EMPIEZA, CAMBIO
    )


def test_t5b_the_cut_is_inclusive_and_after_it_never():
    """T5. Given anotado justo en el cambio, o un microsegundo después / Then sí; no."""
    assert _tramo().admite(CAMBIO, 1, EMPIEZA, CAMBIO)
    assert not _tramo().admite(CAMBIO + timedelta(microseconds=1), 1, EMPIEZA, CAMBIO)


@pytest.mark.parametrize("falta", ["hasta", "ultimo_hoyo", "empezada"])
def test_t6_without_the_times_of_old_data_nothing_counts(falta):
    """T6. Given datos de antes sin hora del cambio, sin último hoyo o sin inicio / Then no."""
    tramo = _tramo(**({falta: None} if falta != "empezada" else {}))
    empezada = None if falta == "empezada" else EMPIEZA

    assert not tramo.admite(ANTES, 1, empezada, CAMBIO)


def test_t7_a_time_with_zone_is_compared_in_utc():
    """T7. Given la hora con zona +01:00 diez minutos antes del cambio / Then vale."""
    madrid = timezone(timedelta(hours=1))
    con_zona = ANTES.replace(tzinfo=UTC).astimezone(madrid)

    assert _tramo().admite(con_zona, 1, EMPIEZA, CAMBIO)
