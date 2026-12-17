"""
La tarjeta dice cuántos golpes recibe en esa partida (Agustín, 17 dic 2026; B11 del Kind).

«HCP de juego 17 · neto 78» con bruto 78 (match play: recibe 0, el reparto va sobre la
diferencia) o «Scratch» en un foursomes con hándicap confundían. Ahora, en todas las
modalidades, los golpes que recibe en esa partida (la suma de los de cada hoyo, la misma
cuenta que da el neto). En stroke play individual, con 18 hoyos, coincide con su HCP de juego.

| Caso | Modalidad                                | ES                          | EN                          |
|------|------------------------------------------|-----------------------------|-----------------------------|
| G1   | Stroke play, HCP de juego 14             | Recibe 14 golpes · neto N   | Receives 14 strokes · net N |
| G2   | Match play: recibe 3 (HCP de juego 17)   | Recibe 3 golpes · neto N    | Receives 3 strokes · net N  |
| G3   | Match play: el de menos HCP, 0           | Sin golpes · neto N         | No strokes · net N          |
| G4   | Foursomes: la pareja recibe 5            | Recibe 5 golpes (no Scratch)| Receives 5 strokes          |
| G5   | Recibe 1                                 | Recibe 1 golpe              | Receives 1 stroke           |
| G6   | HCP «plus»: devuelve 2 / 1               | Devuelve 2 golpes / 1 golpe | Gives back 2 strokes / 1    |
| G7   | En juego                                 | Tras el 9 · Recibe …        | Thru 9 · Receives …         |
"""

from datetime import date, datetime

import pytest

from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    HoyoDeLaTarjeta,
    Instantanea,
    TarjetaDelJugador,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.share.infrastructure.imagen.plantillas import svg_de
from src.modules.user.domain.value_objects.language import Language

ES, EN = Language.ES, Language.EN


def _tarjeta(recibidos: list[int], hcp: int | None, jugados: int = 18, con_puntos=True):
    """Pares 4, cinco golpes por hoyo; `recibidos`, los de los primeros hoyos (el resto, 0)."""
    por_hoyo = recibidos + [0] * (18 - len(recibidos))
    hoyos = tuple(
        HoyoDeLaTarjeta.de(n, 4, 5 if n <= jugados else None, False, por_hoyo[n - 1])
        for n in range(1, 19)
    )
    return TarjetaDelJugador(("Ana",), hcp, con_puntos, hoyos)


def _svg(tarjeta, idioma, estado=EstadoDelJuego.FINAL) -> str:
    instantanea = Instantanea(
        titulo="Copa",
        subtitulo="Match play",
        dia=date(2026, 12, 17),
        estado=estado,
        momento=datetime(2026, 12, 17, 9, 0),
        quien_comparte="Agustín",
        contenido=tarjeta,
    )
    return svg_de(
        instantanea, ShareKind.SCORECARD, ShareScope.QUICK_MATCH, Theme.LIGHT, idioma, "UTC"
    )


@pytest.mark.parametrize(
    ("recibidos", "hcp", "idioma", "esperado"),
    [
        ([1] * 14, 14, ES, ">Recibe 14 golpes · neto 76<"),
        ([1] * 14, 14, EN, ">Receives 14 strokes · net 76<"),
        ([1, 1, 1], 17, ES, ">Recibe 3 golpes · neto 87<"),
        ([1, 1, 1], 17, EN, ">Receives 3 strokes · net 87<"),
        ([], 12, ES, ">Sin golpes · neto 90<"),
        ([], 12, EN, ">No strokes · net 90<"),
        ([1] * 5, None, ES, ">Recibe 5 golpes · neto 85<"),
        ([1], 3, ES, ">Recibe 1 golpe · neto 89<"),
        ([1], 3, EN, ">Receives 1 stroke · net 89<"),
        ([-1, -1], -2, ES, ">Devuelve 2 golpes · neto 92<"),
        ([-1, -1], -2, EN, ">Gives back 2 strokes · net 92<"),
        ([-1], -1, ES, ">Devuelve 1 golpe · neto 91<"),
        ([-1], -1, EN, ">Gives back 1 stroke · net 91<"),
    ],
)
def test_g1_g6_card_says_the_strokes_received_in_that_game(recibidos, hcp, idioma, esperado):
    """
    Given: una tarjeta terminada (90 golpes) con esos golpes recibidos y ese HCP de juego
    When: se compone
    Then: cuántos golpes recibe (o devuelve) y el neto; ni «HCP de juego» ni «Scratch»
    """
    svg = _svg(_tarjeta(recibidos, hcp), idioma)

    assert esperado in svg
    assert "HCP" not in svg and "Scratch" not in svg


def test_g4_foursomes_pair_with_strokes_is_not_scratch():
    """Given: la tarjeta de una pareja de foursomes (sin HCP propio, sin puntos) Then: recibe."""
    svg = _svg(_tarjeta([1] * 5, None, con_puntos=False), EN)

    assert ">Receives 5 strokes · net 85<" in svg


@pytest.mark.parametrize(
    ("idioma", "esperado"),
    [
        (ES, ">Tras el 9 · Recibe 3 golpes · neto 42<"),
        (EN, ">Thru 9 · Receives 3 strokes · net 42<"),
    ],
)
def test_g7_live_card_keeps_the_last_hole(idioma, esperado):
    """Given: una tarjeta en juego tras el 9 que recibe 3 When: se compone Then: los dos."""
    svg = _svg(_tarjeta([1, 1, 1], 17, jugados=9), idioma, EstadoDelJuego.LIVE)

    assert esperado in svg


@pytest.mark.parametrize(("recibidos", "total"), [([1] * 14, 14), ([], 0), ([-1, -1], -2)])
def test_g8_strokes_received_is_the_sum_of_every_hole(recibidos, total):
    """Given: los golpes de cada hoyo When: se piden los de la partida Then: su suma."""
    assert _tarjeta(recibidos, None, jugados=9).golpes_recibidos == total
