"""
La imagen de un compartido: SVG con la marca, pintado a PNG con resvg (ADR-068, bloque D).

| Caso | Situación                                            | Resultado                          |
|------|------------------------------------------------------|------------------------------------|
| D1   | Cada clasificación, claro y oscuro                  | PNG de 1200 x 630                  |
| D2   | Claro / oscuro                                       | Fondo Deep Forest / Sand           |
| D3   | El peor caso (nombres largos, cinco filas)           | Menos de 300 KB                    |
| D4   | Nombre de 60 caracteres                              | Cortado con «…»                    |
| D5   | Nombre con `<`, `&`, comillas o emoji                | Escapado; el SVG sigue valiendo    |
| D6   | Idioma `en`                                          | Los textos en inglés               |
| D10  | La misma instantánea dos veces                       | Los mismos bytes                   |
| D11  | Tres a la vez con dos huecos                         | La tercera espera                  |
| D11  | Más que el tope                                      | PintorOcupadoError                 |
| H6   | Cada fuente                                          | Con su licencia OFL al lado        |
"""

import asyncio
import io
import threading
import time
from datetime import date, datetime
from xml.etree import ElementTree

import pytest
from PIL import Image

from src.modules.share.application.exceptions import PintorOcupadoError
from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    FilaDeLaTabla,
    Instantanea,
    MarcadorRyder,
    ModoDeLaTabla,
    PartidoRyder,
    TablaDeStrokePlay,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareScope, Theme
from src.modules.share.infrastructure.imagen.pintor_svg import FUENTES, PintorSvg
from src.modules.share.infrastructure.imagen.plantillas import svg_de
from src.modules.user.domain.value_objects.language import Language

ZONA = "Europe/Madrid"
MENOS = "\u2212"
ES, EN = Language.ES, Language.EN


def _filas(nombre: str = "Agustín E.", n: int = 5) -> tuple[FilaDeLaTabla, ...]:
    return tuple(
        FilaDeLaTabla(12 + i, i == 1, nombre, 36 - i, 80 + i, 70 + i, i == 2) for i in range(n)
    )


def _instantanea(contenido, estado=EstadoDelJuego.LIVE) -> Instantanea:
    return Instantanea(
        titulo="Liga Invierno · Jornada 3",
        subtitulo="Stableford",
        dia=date(2026, 12, 13),
        estado=estado,
        momento=datetime(2026, 12, 13, 12, 40),
        quien_comparte="Agustín",
        contenido=contenido,
    )


CONTENIDOS = {
    "ryder": MarcadorRyder("Los del Norte", "Los del Sur", 8.5, 5.5),
    "stableford_ventana": TablaDeStrokePlay(
        TipoDeTabla.STABLEFORD, 32, ModoDeLaTabla.WINDOW, _filas()
    ),
    "stableford_podio": TablaDeStrokePlay(TipoDeTabla.STABLEFORD, 32, ModoDeLaTabla.TOP, _filas()),
    "medal": TablaDeStrokePlay(TipoDeTabla.MEDAL, 32, ModoDeLaTabla.WINDOW, _filas()),
    "pocos": TablaDeStrokePlay(TipoDeTabla.MEDAL, 2, ModoDeLaTabla.TOP, _filas(n=2)),
    "partido_final": PartidoRyder(
        "FOURBALL",
        "Norte",
        "Sur",
        ("Agustín E.", "Carlos M."),
        ("Pablo G.", "Javier R."),
        "2&1",
        "A",
        None,
    ),
    "partido_en_juego": PartidoRyder(
        "SINGLES", "Norte", "Sur", ("Agustín E.",), ("Pablo G.",), "3UP", "B", 12
    ),
    "partido_empatado": PartidoRyder(
        "FOURSOMES", "Norte", "Sur", ("A", "B"), ("C", "D"), "AS", "HALVED", None
    ),
}


def _scope(cual: str) -> ShareScope:
    return ShareScope.RYDER_MATCH if cual.startswith("partido") else ShareScope.OVERALL


_FONDO = {Theme.LIGHT: (0x22, 0x2D, 0x24), Theme.DARK: (0xE8, 0xDD, 0xCE)}


@pytest.fixture(scope="module")
def pintor() -> PintorSvg:
    return PintorSvg()


@pytest.mark.parametrize("tema", list(Theme))
@pytest.mark.parametrize("cual", list(CONTENIDOS))
async def test_d1_d2_each_standings_and_theme_is_a_1200x630_png(pintor, cual, tema):
    """
    Given: cada clase de clasificación
    When: se pinta en claro y en oscuro
    Then: un PNG de 1200 x 630 con el fondo de su tema, por debajo de 300 KB
    """
    datos = await pintor.pinta(_instantanea(CONTENIDOS[cual]), _scope(cual), tema, ES, ZONA)

    imagen = Image.open(io.BytesIO(datos))
    assert imagen.format == "PNG"
    assert imagen.size == (1200, 630)
    assert imagen.convert("RGB").getpixel((4, 4)) == _FONDO[tema]
    assert len(datos) < 300 * 1024


async def test_d3_worst_case_stays_under_300_kb(pintor):
    """
    Given: cinco filas con nombres largos y raros, en juego
    When: se pinta en los dos temas
    Then: menos de 300 KB (el tope de WhatsApp)
    """
    tabla = TablaDeStrokePlay(
        TipoDeTabla.MEDAL, 999, ModoDeLaTabla.WINDOW, _filas("Ñandú Ölmez-Wójcik " * 4)
    )
    for tema in Theme:
        datos = await pintor.pinta(_instantanea(tabla), ShareScope.OVERALL, tema, ES, ZONA)
        assert len(datos) < 300 * 1024


def test_d4_long_name_is_cut_with_an_ellipsis():
    """
    Given: un nombre de 60 caracteres
    When: se compone el SVG
    Then: sale cortado con «…», nunca entero
    """
    largo = "Bartolomé" * 7
    tabla = TablaDeStrokePlay(TipoDeTabla.STABLEFORD, 5, ModoDeLaTabla.TOP, _filas(largo))

    svg = svg_de(_instantanea(tabla), ShareScope.OVERALL, Theme.LIGHT, ES, ZONA)

    assert largo not in svg
    assert "…" in svg


async def test_d5_hostile_names_are_escaped_and_the_svg_stays_valid(pintor):
    """
    Given: nombres y título con `<script>`, `&`, comillas y un emoji
    When: se compone y se pinta
    Then: el SVG es XML válido, sin la etiqueta, y se pinta
    """
    raro = '<script>alert("x")</script> & 🏌️'
    partido = PartidoRyder("SINGLES", raro, raro, (raro,), (raro,), "2&1", "A", None)
    instantanea = Instantanea(
        raro, raro, None, EstadoDelJuego.FINAL, datetime(2026, 1, 1), raro, partido
    )

    svg = svg_de(instantanea, ShareScope.OVERALL, Theme.DARK, ES, ZONA)

    ElementTree.fromstring(svg)
    assert "<script>" not in svg
    assert Image.open(
        io.BytesIO(await pintor.pinta(instantanea, ShareScope.OVERALL, Theme.DARK, ES, ZONA))
    ).size == (
        1200,
        630,
    )


def test_d6_english_snapshot_gives_english_texts():
    """
    Given: la general de una franja compartida en inglés, en juego a las 12:40 UTC
    When: se compone el SVG
    Then: sus textos en inglés, con la hora de Madrid en 12 horas
    """
    tabla = CONTENIDOS["stableford_ventana"]

    svg = svg_de(_instantanea(tabla), ShareScope.OVERALL, Theme.LIGHT, EN, ZONA)

    # Las cabeceras y el chip van en mayúsculas, como en el canvas
    assert "PLAYER" in svg and "POINTS" in svg
    assert "LIVE · 1:40 PM" in svg
    assert "JUGADOR" not in svg


def test_d6_spanish_snapshot_gives_the_madrid_hour():
    """
    Given: lo mismo en castellano
    Then: «EN JUEGO · 13:40» y los medios puntos
    """
    svg = svg_de(_instantanea(CONTENIDOS["ryder"]), ShareScope.OVERALL, Theme.LIGHT, ES, ZONA)

    assert "EN JUEGO · 13:40" in svg
    assert "8½" in svg and "5½" in svg


async def test_d10_same_snapshot_gives_the_same_bytes(pintor):
    """
    Given: la misma instantánea
    When: se pinta dos veces
    Then: los mismos bytes (solo las fuentes empaquetadas)
    """
    instantanea = _instantanea(CONTENIDOS["medal"])

    primera = await pintor.pinta(instantanea, ShareScope.ROUND, Theme.LIGHT, ES, ZONA)
    segunda = await pintor.pinta(instantanea, ShareScope.ROUND, Theme.LIGHT, ES, ZONA)

    assert primera == segunda


async def test_d11_third_render_waits_for_a_free_slot():
    """
    Given: un pintor de dos huecos cuyo pintado tarda
    When: se piden tres a la vez
    Then: nunca hay más de dos pintando a la vez, y las tres acaban
    """
    a_la_vez = 0
    maximo = 0
    cerrojo = threading.Lock()

    def lento(_svg: str) -> bytes:
        nonlocal a_la_vez, maximo
        with cerrojo:
            a_la_vez += 1
            maximo = max(maximo, a_la_vez)
        time.sleep(0.05)
        with cerrojo:
            a_la_vez -= 1
        return b"png"

    pintor = PintorSvg(pintar=lento, concurrentes=2, tope_s=2.0)
    instantanea = _instantanea(CONTENIDOS["ryder"])

    resultados = await asyncio.gather(
        *(pintor.pinta(instantanea, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA) for _ in range(3))
    )

    assert resultados == [b"png"] * 3
    assert maximo == 2


async def test_d11_waiting_longer_than_the_deadline_for_a_slot_raises_busy():
    """
    Given: un pintor de un hueco ocupado por un pintado lento
    When: llega otra y espera más que el tope
    Then: PintorOcupadoError (la ruta contesta 503 sin caché); la primera acaba bien
    """

    def lento(_svg: str) -> bytes:
        time.sleep(0.3)
        return b"png"

    pintor = PintorSvg(pintar=lento, concurrentes=1, tope_s=0.05)
    instantanea = _instantanea(CONTENIDOS["ryder"])
    primera = asyncio.create_task(
        pintor.pinta(instantanea, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA)
    )
    await asyncio.sleep(0.01)

    with pytest.raises(PintorOcupadoError):
        await pintor.pinta(instantanea, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA)

    assert await primera == b"png"


async def test_d11_slot_is_freed_when_the_thread_ends_not_when_the_request_is_cancelled():
    """
    Given: un pintado lento en el único hueco cuya petición se cancela (el cliente se fue)
    When: llega otra mientras el hilo sigue pintando
    Then: no hay hueco (el hilo sigue usando la CPU); cuando acaba, sí
    """
    terminado = threading.Event()

    def lento(_svg: str) -> bytes:
        time.sleep(0.2)
        terminado.set()
        return b"png"

    pintor = PintorSvg(pintar=lento, concurrentes=1, tope_s=0.02)
    instantanea = _instantanea(CONTENIDOS["ryder"])
    primera = asyncio.create_task(
        pintor.pinta(instantanea, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA)
    )
    await asyncio.sleep(0.01)
    primera.cancel()

    with pytest.raises(PintorOcupadoError):
        await pintor.pinta(instantanea, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA)

    await asyncio.to_thread(terminado.wait, 2)
    await asyncio.sleep(0.05)
    assert await pintor.pinta(instantanea, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA) == b"png"


async def test_d11_any_error_while_painting_is_busy_and_frees_the_slot():
    """
    Given: un pintado que falla
    When: se pide dos veces
    Then: las dos, PintorOcupadoError (nunca un 500), y el hueco no se pierde
    """

    def roto(_svg: str) -> bytes:
        raise RuntimeError("resvg")

    pintor = PintorSvg(pintar=roto, concurrentes=1, tope_s=0.5)
    instantanea = _instantanea(CONTENIDOS["ryder"])

    for _ in range(2):
        with pytest.raises(PintorOcupadoError):
            await pintor.pinta(instantanea, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA)


def test_h6_every_font_has_its_ofl_license_beside_it():
    """
    Given: las fuentes empaquetadas
    Then: hay al menos una, todas TTF, y junto a ellas la licencia SIL OFL 1.1
    """
    assert FUENTES
    assert all(f.suffix == ".ttf" for f in FUENTES)
    licencia = FUENTES[0].parent / "OFL.txt"
    assert "SIL Open Font License, Version 1.1" in licencia.read_text(encoding="utf-8")


def test_d5_characters_outside_xml_are_removed():
    """
    Given: un nombre con un carácter de control (`\\x01`), que XML 1.0 no admite
    When: se compone el SVG
    Then: el carácter no está y el SVG sigue siendo XML válido
    """
    tabla = TablaDeStrokePlay(
        TipoDeTabla.STABLEFORD, 5, ModoDeLaTabla.TOP, _filas("Ana\x01 G.\x0b")
    )

    svg = svg_de(_instantanea(tabla), ShareScope.OVERALL, Theme.LIGHT, ES, ZONA)

    assert "\x01" not in svg and "\x0b" not in svg
    ElementTree.fromstring(svg)
    assert "Ana G." in svg


def _medal(modo: ModoDeLaTabla, tras: int | None = None) -> TablaDeStrokePlay:
    valores = (-3, 0, 2)
    filas = tuple(
        FilaDeLaTabla(i + 1, False, f"J{i}", v, 80 + i, None, i == 1, tras)
        for i, v in enumerate(valores)
    )
    return TablaDeStrokePlay(TipoDeTabla.MEDAL, 3, modo, filas)


def test_b4_medal_shows_net_to_par_and_gross_strokes():
    """
    Given: un Medal con netos -3, par y +2 respecto al par
    When: se compone el SVG (ventana y podio)
    Then: la columna Neto y la cifra grande, respecto al par («-3», «Par», «+2»); los
        golpes brutos, tal cual (el menos, el tipográfico)
    """
    ventana = svg_de(
        _instantanea(_medal(ModoDeLaTabla.WINDOW)), ShareScope.ROUND, Theme.LIGHT, ES, ZONA
    )
    podio = svg_de(_instantanea(_medal(ModoDeLaTabla.TOP)), ShareScope.ROUND, Theme.LIGHT, ES, ZONA)

    for valor in (f">{MENOS}3<", ">Par<", ">+2<", ">80<", ">81<"):
        assert valor in ventana
    assert "81 golpes · neto Par" in ventana
    assert f">{MENOS}3<" in podio and "80 GOLPES" in podio


def test_b18_live_rows_say_how_many_holes_they_have_played():
    """
    Given: filas en juego que llevan 12 hoyos
    When: se compone el SVG en castellano y en inglés
    Then: «Tras el 12» / «Thru 12» en las filas
    """
    tabla = _medal(ModoDeLaTabla.WINDOW, tras=12)

    assert "Tras el 12" in svg_de(_instantanea(tabla), ShareScope.ROUND, Theme.LIGHT, ES, ZONA)
    assert "Thru 12" in svg_de(_instantanea(tabla), ShareScope.ROUND, Theme.LIGHT, EN, ZONA)
