"""
La tarjeta dice cuántos golpes recibe y marca dónde (Agustín, 17 dic 2026; B11 del Kind).

«HCP de juego 17 · neto 78» con bruto 78 (match play: recibe 0, el reparto va sobre la
diferencia) o «Scratch» en un foursomes con hándicap confundían. Ahora, en todas las
modalidades, los golpes que recibe en lo JUGADO (bruto - recibidos = neto), y en la tabla
un punto por golpe en la fila del par de cada hoyo, jugado o no (hueco, el que devuelve).

| Caso | Situación                                | ES                          | EN                          |
|------|------------------------------------------|-----------------------------|-----------------------------|
| G1   | Stroke play, 14 recibidos                | Recibe 14 golpes · neto N   | Receives 14 strokes · net N |
| G2   | Match play: recibe 3                     | Recibe 3 golpes · neto N    | Receives 3 strokes · net N  |
| G3   | Match play: el de menos HCP, 0           | Sin golpes · neto N         | No strokes · net N          |
| G4   | Foursomes: la pareja recibe 5            | Recibe 5 golpes (no Scratch)| Receives 5 strokes          |
| G5   | Recibe 1                                 | Recibe 1 golpe              | Receives 1 stroke           |
| G6   | HCP «plus»: da 2 / 1                     | Devuelve 2 golpes / 1 golpe | Gives 2 strokes / 1 stroke  |
| G7   | En juego tras el 9, 14 en la tarjeta     | Tras el 9 · Recibe 7 golpes · neto 38                     |
| G8   | La cuenta                                | Solo los hoyos jugados                                    |
| P1   | Los puntos                               | Uno por golpe (dos si recibe dos), en los 18 hoyos        |
| P2   | El que devuelve                          | Punto hueco                                               |
| P3   | Dónde y de qué color                     | En la celda del hoyo, fila del par, tinta del tema        |
"""

import re
from datetime import date, datetime
from xml.etree import ElementTree

import pytest

from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    HoyoDeLaTarjeta,
    Instantanea,
    TarjetaDelJugador,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.share.infrastructure.imagen.base import COLORES
from src.modules.share.infrastructure.imagen.plantillas import svg_de
from src.modules.user.domain.value_objects.language import Language

ES, EN = Language.ES, Language.EN
SVG = "{http://www.w3.org/2000/svg}"


def _tarjeta(recibidos: list[int], jugados: int = 18, con_puntos=True) -> TarjetaDelJugador:
    """Pares 4, cinco golpes por hoyo; `recibidos`, los de los primeros hoyos (el resto, 0)."""
    por_hoyo = recibidos + [0] * (18 - len(recibidos))
    hoyos = tuple(
        HoyoDeLaTarjeta.de(n, 4, 5 if n <= jugados else None, False, por_hoyo[n - 1])
        for n in range(1, 19)
    )
    return TarjetaDelJugador(("Ana",), con_puntos, hoyos)


def _svg(tarjeta, idioma=ES, estado=EstadoDelJuego.FINAL, tema=Theme.LIGHT) -> str:
    instantanea = Instantanea(
        titulo="Copa",
        subtitulo="Match play",
        dia=date(2026, 12, 17),
        estado=estado,
        momento=datetime(2026, 12, 17, 9, 0),
        quien_comparte="Agustín",
        contenido=tarjeta,
    )
    return svg_de(instantanea, ShareKind.SCORECARD, ShareScope.QUICK_MATCH, tema, idioma, "UTC")


@pytest.mark.parametrize(
    ("recibidos", "idioma", "esperado"),
    [
        ([1] * 14, ES, ">Recibe 14 golpes · neto 76<"),
        ([1] * 14, EN, ">Receives 14 strokes · net 76<"),
        ([1, 1, 1], ES, ">Recibe 3 golpes · neto 87<"),
        ([1, 1, 1], EN, ">Receives 3 strokes · net 87<"),
        ([], ES, ">Sin golpes · neto 90<"),
        ([], EN, ">No strokes · net 90<"),
        ([1] * 5, ES, ">Recibe 5 golpes · neto 85<"),
        ([1], ES, ">Recibe 1 golpe · neto 89<"),
        ([1], EN, ">Receives 1 stroke · net 89<"),
        ([-1, -1], ES, ">Devuelve 2 golpes · neto 92<"),
        ([-1, -1], EN, ">Gives 2 strokes · net 92<"),
        ([-1], ES, ">Devuelve 1 golpe · neto 91<"),
        ([-1], EN, ">Gives 1 stroke · net 91<"),
    ],
)
def test_render_finished_card_says_strokes_received_and_net(recibidos, idioma, esperado):
    """
    Given: una tarjeta terminada (90 golpes) con esos golpes recibidos (G1-G6)
    When: se compone su imagen
    Then: cuántos golpes recibe (o da) y el neto; ni «HCP de juego» ni «Scratch»
    """
    svg = _svg(_tarjeta(recibidos), idioma)

    assert esperado in svg
    assert "HCP" not in svg and "Scratch" not in svg


def test_render_foursomes_pair_card_with_strokes_says_receives_not_scratch():
    """
    Given: la tarjeta de una pareja de foursomes (sin puntos) que recibe 5 (G4)
    When: se compone su imagen
    Then: «Receives 5 strokes · net 85»
    """
    svg = _svg(_tarjeta([1] * 5, con_puntos=False), EN)

    assert ">Receives 5 strokes · net 85<" in svg


@pytest.mark.parametrize(
    ("idioma", "esperado"),
    [
        (ES, ">Tras el 9 · Recibe 7 golpes · neto 38<"),
        (EN, ">Thru 9 · Receives 7 strokes · net 38<"),
    ],
)
def test_render_live_card_counts_only_strokes_of_holes_played(idioma, esperado):
    """
    Given: una tarjeta en juego tras el 9 que recibe en los hoyos 1-7 y 10-16 (14) (G7)
    When: se compone su imagen
    Then: los de lo jugado (7) y el neto de lo jugado (45 - 7 = 38)
    """
    tarjeta = _tarjeta([1] * 7 + [0, 0] + [1] * 7, jugados=9)

    assert esperado in _svg(tarjeta, idioma, EstadoDelJuego.LIVE)


@pytest.mark.parametrize(
    ("recibidos", "jugados", "total"),
    [([1] * 14, 18, 14), ([1] * 14, 9, 9), ([], 18, 0), ([-1, -1], 18, -2), ([2, 1], 1, 2)],
)
def test_strokes_received_counts_only_holes_played(recibidos, jugados, total):
    """
    Given: los golpes de cada hoyo y los hoyos jugados (G8)
    When: se piden los golpes recibidos de la tarjeta
    Then: la suma de los de los hoyos jugados
    """
    assert _tarjeta(recibidos, jugados=jugados).golpes_recibidos == total


def _puntos(svg: str) -> dict[int, list[ElementTree.Element]]:
    """Los puntos de cada hoyo: los círculos de su grupo `recibidos-<hoyo>`."""
    raiz = ElementTree.fromstring(svg)
    return {
        int(g.get("id").rsplit("-", 1)[1]): list(g.iter(f"{SVG}circle"))
        for g in raiz.iter(f"{SVG}g")
        if (g.get("id") or "").startswith("recibidos-")
    }


def test_render_card_marks_one_dot_per_stroke_on_every_hole_played_or_not():
    """
    Given: una tarjeta en juego tras el 9 que recibe uno en el 1, dos en el 5 y uno en el 16
    When: se compone su imagen (P1)
    Then: un punto en el 1, dos en el 5 (uno al lado del otro) y uno en el 16 (sin jugar);
        ninguno en los demás
    """
    tarjeta = _tarjeta([1, 0, 0, 0, 2] + [0] * 10 + [1], jugados=9)

    puntos = _puntos(_svg(tarjeta, estado=EstadoDelJuego.LIVE))

    assert {hoyo: len(c) for hoyo, c in puntos.items()} == {1: 1, 5: 2, 16: 1}
    # Los dos del 5, uno al lado del otro y dentro de su celda (de 732 a 792)
    xs = sorted(float(p.get("cx")) for p in puntos[5])
    assert xs[1] - xs[0] >= 6
    assert xs[0] > 732 + 30 and xs[1] < 792


@pytest.mark.parametrize("tema", list(Theme))
def test_render_card_dots_are_ink_filled_and_hollow_when_giving(tema):
    """
    Given: una tarjeta que recibe en el 1 y da en el 2 (P2, P3)
    When: se compone en claro y en oscuro
    Then: el del 1, relleno de la tinta del tema; el del 2, hueco con el trazo de la tinta;
        los dos en la fila del par de su hoyo, a la derecha de la cifra
    """
    tinta = COLORES[tema].tinta
    svg = _svg(_tarjeta([1, -1]), tema=tema)

    puntos = _puntos(svg)

    (recibe,), (da,) = puntos[1], puntos[2]
    assert recibe.get("fill") == tinta
    assert (da.get("fill"), da.get("stroke")) == ("none", tinta)
    # La celda del hoyo 1 va de 492 a 552 (420 + 72); la fila del par, 26 px bajo la cabecera
    assert 522 < float(recibe.get("cx")) < 552
    assert 552 + 30 < float(da.get("cx")) < 612
    for punto in (recibe, da):
        assert 246 < float(punto.get("cy")) < 272


def test_render_card_without_strokes_has_no_dots():
    """Given: una tarjeta que no recibe When: se compone Then: ningún punto."""
    assert not re.search(r'id="recibidos-', _svg(_tarjeta([])))
