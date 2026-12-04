"""
Los límites de las rutas del número del icono y del token de avisos (ADR-063).

El número cuesta varias consultas (Actividad, competiciones, partidas rápidas): 60 por
minuto, menos que el de Actividad (revisión de seguridad, 3 dic 2026). El token, 20.
"""

from main import app  # noqa: F401 - monta las rutas y registra sus límites
from src.config.rate_limit import limiter


def _limites(ruta: str) -> list[str]:
    return [str(limite.limit) for limite in limiter._route_limits[ruta]]


def test_badge_is_limited_to_60_per_minute():
    """Given la ruta del número / Then 60 por minuto."""
    assert _limites("src.modules.social.infrastructure.api.v1.profile_routes.get_my_badge") == [
        "60 per 1 minute"
    ]


def test_push_token_routes_are_limited_to_20_per_minute():
    """Given las rutas del token / Then 20 por minuto cada una."""
    rutas = "src.modules.user.infrastructure.api.v1.push_routes"
    assert _limites(f"{rutas}.register_my_push_token") == ["20 per 1 minute"]
    assert _limites(f"{rutas}.delete_my_push_token") == ["20 per 1 minute"]


def test_preferences_route_is_limited_to_20_per_minute():
    """Given la ruta de las preferencias de la cuenta (ADR-064) / Then 20 por minuto."""
    assert _limites(
        "src.modules.user.infrastructure.api.v1.preferences_routes.update_my_preferences"
    ) == ["20 per 1 minute"]
