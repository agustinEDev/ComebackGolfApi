"""
A quién cambia el número del icono en las competiciones (ADR-063, decisión del 4 dic).

- Una ronda que cambia: el organizador, los capitanes (sobres) y los jugadores de sus
  partidos, de antes y de después, sin repetir.
- Sin Ryder (sin capitanes): el organizador y los jugadores.
"""

from unittest.mock import MagicMock

from src.modules.competition.application.services.numero_del_icono import (
    los_que_organizan,
    numeros_de,
    numeros_de_la_ronda,
)
from src.modules.user.domain.value_objects.aviso_push import PushKind
from src.modules.user.domain.value_objects.user_id import UserId


def _partido(*jugadores):
    partido = MagicMock()
    partido.team_a_players = [MagicMock(user_id=jugadores[0])]
    partido.team_b_players = [MagicMock(user_id=j) for j in jugadores[1:]]
    return partido


def _competicion(organizador, capitanes=None):
    competicion = MagicMock()
    competicion.creator_id = organizador
    if capitanes is None:
        competicion.ryder_cup = None
    else:
        competicion.ryder_cup.captain.side_effect = lambda equipo: capitanes[equipo]
    return competicion


def test_numeros_de_la_ronda_reach_organizer_captains_and_players_once():
    """
    Given: Una Ryder con organizador, dos capitanes (uno también juega) y partidos de
           antes y de después que comparten un jugador
    When: Se calculan los números de la ronda
    Then: Un BADGE por persona, sin repetir
    """
    org, cap_a, cap_b, ana, luis, eva = (UserId.generate() for _ in range(6))
    competicion = _competicion(org, {"A": cap_a, "B": cap_b})

    avisos = numeros_de_la_ronda(
        competicion, [_partido(ana, luis)], [_partido(ana, eva), _partido(cap_a, luis)]
    )

    assert sorted(str(a.user_id.value) for a in avisos) == sorted(
        str(u.value) for u in (org, cap_a, cap_b, ana, luis, eva)
    )
    assert all(a.kind is PushKind.BADGE for a in avisos)


def test_los_que_organizan_without_ryder_is_only_the_organizer():
    """Given una competición sin Ryder / Then solo su organizador."""
    org = UserId.generate()

    assert los_que_organizan(_competicion(org)) == {org}


def test_numeros_de_skips_repeated_users():
    """Given el mismo usuario dos veces / Then un solo BADGE."""
    ana = UserId.generate()

    assert len(numeros_de([ana, ana])) == 1
