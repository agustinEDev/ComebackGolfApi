"""
Los textos de un compartido con un número delante concuerdan con él (B10 del Kind, 17 dic).

La general de una Ryder decía «1 puntos repartidos». Con uno (o medio punto), el singular;
con cero o más de uno, el plural. Lo mismo en inglés.

| Caso | Situación                                     | ES                          | EN                       |
|------|-----------------------------------------------|-----------------------------|--------------------------|
| P1   | Ryder con 1 punto repartido                   | 1 punto repartido           | 1 point played           |
| P2   | Ryder con medio punto                         | ½ punto repartido           | ½ point played           |
| P3   | Ryder con 1½, 14 o 0                          | N puntos repartidos         | N points played          |
| P4   | Stroke play con 1 jugador / con 2             | 1 jugador / 2 jugadores     | 1 player / 2 players     |
| P5   | Tarjeta con 1 punto Stableford                | 1 punto                     | 1 point                  |
| P6   | Tarjeta con 1 golpe (hoyo en uno, en juego)   | GOLPE bajo la cifra         | STROKE                   |
| P7   | Ventana Stableford con 1 punto                | 1 punto stableford          | 1 stableford point       |
| P8   | Ventana Medal con 1 golpe bruto               | 1 golpe · neto …            | 1 stroke · net …         |
| P9   | Podio Stableford con 1 punto                  | PUNTO STABLEFORD            | STABLEFORD POINT         |
| P10  | Podio Medal con 1 golpe bruto                 | NETO · 1 GOLPE              | NET · 1 STROKE           |
"""

from datetime import date, datetime

import pytest

from src.modules.share.application.textos_del_compartido import pie
from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    FilaDeLaTabla,
    HoyoDeLaTarjeta,
    Instantanea,
    MarcadorRyder,
    ModoDeLaTabla,
    TablaDeStrokePlay,
    TarjetaDelJugador,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.share.infrastructure.imagen.plantillas import svg_de
from src.modules.user.domain.value_objects.language import Language

ES, EN = Language.ES, Language.EN
ZONA = "Europe/Madrid"


def _instantanea(contenido) -> Instantanea:
    return Instantanea(
        titulo="Copa",
        subtitulo="Stableford",
        dia=date(2026, 12, 17),
        estado=EstadoDelJuego.LIVE,
        momento=datetime(2026, 12, 17, 9, 0),
        quien_comparte="Agustín",
        contenido=contenido,
    )


@pytest.mark.parametrize(
    ("a", "b", "idioma", "esperado"),
    [
        (0.5, 0.5, ES, "Ryder Cup · 1 punto repartido"),
        (1.0, 0.0, EN, "Ryder Cup · 1 point played"),
        (0.5, 0.0, ES, "Ryder Cup · ½ punto repartido"),
        (0.0, 0.5, EN, "Ryder Cup · ½ point played"),
        (1.0, 0.5, ES, "Ryder Cup · 1½ puntos repartidos"),
        (8.5, 5.5, ES, "Ryder Cup · 14 puntos repartidos"),
        (8.5, 5.5, EN, "Ryder Cup · 14 points played"),
        (0.0, 0.0, ES, "Ryder Cup · 0 puntos repartidos"),
    ],
)
def test_p1_p3_ryder_footer_agrees_with_the_points(a, b, idioma, esperado):
    """
    Given: la general de una Ryder con esos puntos
    When: se pide el pie
    Then: singular con uno o medio; plural con cero o más de uno
    """
    assert pie(_instantanea(MarcadorRyder("Norte", "Sur", a, b)), idioma) == esperado


@pytest.mark.parametrize(
    ("jugadores", "idioma", "esperado"),
    [
        (1, ES, "Medal · 1 jugador"),
        (1, EN, "Medal · 1 player"),
        (2, ES, "Medal · 2 jugadores"),
        (2, EN, "Medal · 2 players"),
    ],
)
def test_p4_stroke_play_footer_agrees_with_the_players(jugadores, idioma, esperado):
    """Given: un Medal con 1 o 2 jugadores When: se pide el pie Then: concuerda."""
    tabla = TablaDeStrokePlay(TipoDeTabla.MEDAL, jugadores, ModoDeLaTabla.TOP, ())

    assert pie(_instantanea(tabla), idioma) == esperado


def _tarjeta_de_un_hoyo(golpes: int, par: int) -> TarjetaDelJugador:
    hoyos = [HoyoDeLaTarjeta.de(1, par, golpes, False, 0)]
    hoyos += [HoyoDeLaTarjeta.de(n, 4, None, False, 0) for n in range(2, 19)]
    return TarjetaDelJugador(("Ana",), None, True, tuple(hoyos))


def _svg(contenido, kind: ShareKind, idioma: Language) -> str:
    return svg_de(_instantanea(contenido), kind, ShareScope.QUICK_MATCH, Theme.LIGHT, idioma, ZONA)


@pytest.mark.parametrize(
    ("idioma", "singular", "plural"), [(ES, ">1 punto<", "1 puntos"), (EN, ">1 point<", "1 points")]
)
def test_p5_card_with_one_stableford_point_says_point(idioma, singular, plural):
    """
    Given: una tarjeta en juego con un bogey en un par 4 (1 punto Stableford)
    When: se compone
    Then: el chip dice «1 punto» / «1 point»
    """
    svg = _svg(_tarjeta_de_un_hoyo(5, 4), ShareKind.SCORECARD, idioma)

    assert singular in svg and plural not in svg


@pytest.mark.parametrize(("idioma", "singular"), [(ES, ">GOLPE<"), (EN, ">STROKE<")])
def test_p6_card_with_one_stroke_says_stroke(idioma, singular):
    """
    Given: una tarjeta en juego con un hoyo en uno en el primero (1 golpe)
    When: se compone
    Then: bajo la cifra grande, «GOLPE» / «STROKE»; con 5 golpes, el plural
    """
    assert singular in _svg(_tarjeta_de_un_hoyo(1, 3), ShareKind.SCORECARD, idioma)
    assert singular[:-1] + "S<" in _svg(_tarjeta_de_un_hoyo(5, 4), ShareKind.SCORECARD, idioma)


def _tabla(tipo: TipoDeTabla, modo: ModoDeLaTabla, valor: int, brutos: int) -> TablaDeStrokePlay:
    fila = FilaDeLaTabla(1, False, "Ana", valor, brutos, None, True)
    return TablaDeStrokePlay(tipo, 3, modo, (fila,))


@pytest.mark.parametrize(
    ("idioma", "singular"), [(ES, "1 punto stableford<"), (EN, "1 stableford point<")]
)
def test_p7_window_with_one_stableford_point_says_point(idioma, singular):
    """Given: tu fila con 1 punto Stableford When: se compone la ventana Then: singular."""
    tabla = _tabla(TipoDeTabla.STABLEFORD, ModoDeLaTabla.WINDOW, 1, 6)

    assert singular in _svg(tabla, ShareKind.STANDINGS, idioma)


@pytest.mark.parametrize(("idioma", "singular"), [(ES, "1 golpe · neto"), (EN, "1 stroke · net")])
def test_p8_window_with_one_gross_stroke_says_stroke(idioma, singular):
    """Given: tu fila de Medal con 1 golpe bruto When: se compone la ventana Then: singular."""
    tabla = _tabla(TipoDeTabla.MEDAL, ModoDeLaTabla.WINDOW, -2, 1)

    assert singular in _svg(tabla, ShareKind.STANDINGS, idioma)


@pytest.mark.parametrize(
    ("idioma", "singular", "plural"),
    [
        (ES, ">PUNTO STABLEFORD<", ">PUNTOS STABLEFORD<"),
        (EN, ">STABLEFORD POINT<", ">STABLEFORD POINTS<"),
    ],
)
def test_p9_podium_unit_agrees_with_the_leaders_points(idioma, singular, plural):
    """
    Given: el podio Stableford con 1 punto el primero, y con 30
    When: se compone
    Then: la unidad bajo su cifra, en singular y en plural
    """
    uno = _svg(_tabla(TipoDeTabla.STABLEFORD, ModoDeLaTabla.TOP, 1, 6), ShareKind.STANDINGS, idioma)
    treinta = _svg(
        _tabla(TipoDeTabla.STABLEFORD, ModoDeLaTabla.TOP, 30, 90), ShareKind.STANDINGS, idioma
    )

    assert singular in uno and plural in treinta


@pytest.mark.parametrize(
    ("idioma", "singular", "plural"),
    [(ES, "· 1 GOLPE<", "· 80 GOLPES<"), (EN, "· 1 STROKE<", "· 80 STROKES<")],
)
def test_p10_medal_podium_unit_agrees_with_the_gross_strokes(idioma, singular, plural):
    """
    Given: el podio Medal con 1 golpe bruto el primero (en juego), y con 80
    When: se compone
    Then: la unidad bajo su cifra, en singular y en plural
    """
    uno = _svg(_tabla(TipoDeTabla.MEDAL, ModoDeLaTabla.TOP, -2, 1), ShareKind.STANDINGS, idioma)
    ochenta = _svg(_tabla(TipoDeTabla.MEDAL, ModoDeLaTabla.TOP, 8, 80), ShareKind.STANDINGS, idioma)

    assert singular in uno and plural in ochenta
