"""La hora a la que se anotó un golpe en el móvil (la de la cola sin cobertura, ADR-066)."""

from datetime import UTC, datetime

from src.modules.quick_match.domain.entities.quick_match_hole_score import QuickMatchHoleScore


def en_utc_sin_zona(anotado: datetime) -> datetime:
    """En UTC y sin zona, como las horas del servidor; sin zona, ya lo es."""
    if anotado.tzinfo is None:
        return anotado
    return anotado.astimezone(UTC).replace(tzinfo=None)


def gana_el_que_hay(existente: QuickMatchHoleScore, anotado: datetime) -> bool:
    """El último que anota gana: si el golpe que ya hay es posterior al que llega tarde."""
    return existente.updated_at > en_utc_sin_zona(anotado)
