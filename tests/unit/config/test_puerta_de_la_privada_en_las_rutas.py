"""
Guardián: toda ruta GET que lea un torneo por su id (o por el de algo suyo: una ronda, una
inscripción, un partido, una partida, un equipo, una invitación o un sobre) lleva la puerta
de la privada, o está en una lista de excepciones con su
motivo (decisión del dueño, 11 dic 2026; ADR-066). Una ruta nueva sin decidir, falla.
"""

from main import app
from src.modules.competition.infrastructure.api.v1.puerta_de_la_privada import (
    la_competicion_se_ve,
    la_inscripcion_se_ve,
    la_ronda_se_ve,
)
from tests.unit.config.test_rate_limit_routes import _dependencies, _routes

LAS_PUERTAS = {la_competicion_se_ve, la_ronda_se_ve, la_inscripcion_se_ve}

# Las que no llevan la puerta, y por qué
EXCEPCIONES = {
    "get_competition": "la ficha: la regla va dentro de su caso de uso, con lo que ya lee",
    "get_competition_summary": "el resumen público, sin sesión: dice si es privada",
    "get_my_roles_in_competition": "solo sus propios papeles en ella, nada del torneo",
    "get_tee_groups": "lo jugado: su regla, con la llave de la Actividad",
    "get_tee_window_standings": "lo jugado: su regla (403), con la llave de la Actividad",
    "get_overall_standings": "lo jugado: su regla (403), con la llave de la Actividad",
    "get_scratch_standings": "lo jugado: su regla (403), con la llave de la Actividad",
    "get_leaderboard": "lo jugado: su regla (403), con la llave de la Actividad",
    "get_match_detail": "un partido, lo jugado: su regla (403), con la llave de la Actividad",
    "get_scoring_view": "un partido, lo jugado: su regla (403), con la llave de la Actividad",
    "get_tee_group_scoring_view": "una partida, lo jugado: su regla (403), con la llave",
}

# Por el id del torneo o de algo suyo: una ronda, una inscripción, un partido, una partida,
# un equipo, una invitación o un sobre
_IDS = (
    "{competition_id}",
    "{round_id}",
    "{enrollment_id}",
    "{match_id}",
    "{group_id}",
    "{team_id}",
    "{invitation_id}",
    "{envelope_id}",
)


def _las_de_un_torneo():
    for route in _routes(app.routes):
        if "GET" in route.methods and any(i in route.path for i in _IDS):
            yield route


def test_every_get_by_tournament_id_has_the_door_or_a_reason():
    """
    Given: Las rutas GET con el id de un torneo, una ronda o una inscripción
    When: Se miran sus dependencias
    Then: Cada una lleva la puerta de la privada o está en las excepciones, con su motivo
    """
    sin_decidir = [
        f"{route.path} ({route.endpoint.__name__})"
        for route in _las_de_un_torneo()
        if not LAS_PUERTAS & set(_dependencies(route.dependant))
        and route.endpoint.__name__ not in EXCEPCIONES
    ]

    assert sin_decidir == []


def test_every_exception_still_exists_and_has_no_door():
    """
    Given: La lista de excepciones
    When: Se compara con las rutas
    Then: Cada una existe y no lleva la puerta: una que ya la lleve, o que ya no esté, sobra
    """
    sin_puerta = {
        route.endpoint.__name__
        for route in _las_de_un_torneo()
        if not LAS_PUERTAS & set(_dependencies(route.dependant))
    }

    assert set(EXCEPCIONES) == sin_puerta
