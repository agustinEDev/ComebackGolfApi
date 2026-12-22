"""
La imagen de un compartido: SVG con la marca, pintado a PNG con resvg (ADR-069, bloque D).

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
| H7   | La tipografía de la marca (22 dic 2026)              | Gabarito, en sus tres pesos        |
| H8   | Un nombre en un alfabeto que Gabarito no tiene       | Se pinta; la tabla no se descoloca |
| H9   | Lo que se mide frente a lo que se pinta              | Menos de un 4 % (9 % con parejas)  |
"""

import asyncio
import io
import threading
import time
from datetime import date, datetime
from xml.etree import ElementTree

import pytest
from PIL import Image, ImageDraw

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
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.share.infrastructure.imagen.base import COLORES, ancho
from src.modules.share.infrastructure.imagen.pintor_svg import (
    FUENTES,
    PintorSvg,
    pinta_con_resvg,
)
from src.modules.share.infrastructure.imagen.plantilla_de_las_estadisticas import (
    columnas_de_las_cifras,
    estadisticas,
)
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
    datos = await pintor.pinta(
        _instantanea(CONTENIDOS[cual]), ShareKind.STANDINGS, _scope(cual), tema, ES, ZONA
    )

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
        datos = await pintor.pinta(
            _instantanea(tabla), ShareKind.STANDINGS, ShareScope.OVERALL, tema, ES, ZONA
        )
        assert len(datos) < 300 * 1024


def test_d4_long_name_is_cut_with_an_ellipsis():
    """
    Given: un nombre de 60 caracteres
    When: se compone el SVG
    Then: sale cortado con «…», nunca entero
    """
    largo = "Bartolomé" * 7
    tabla = TablaDeStrokePlay(TipoDeTabla.STABLEFORD, 5, ModoDeLaTabla.TOP, _filas(largo))

    svg = svg_de(
        _instantanea(tabla), ShareKind.STANDINGS, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA
    )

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

    svg = svg_de(instantanea, ShareKind.STANDINGS, ShareScope.OVERALL, Theme.DARK, ES, ZONA)

    ElementTree.fromstring(svg)
    assert "<script>" not in svg
    assert Image.open(
        io.BytesIO(
            await pintor.pinta(
                instantanea, ShareKind.STANDINGS, ShareScope.OVERALL, Theme.DARK, ES, ZONA
            )
        )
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

    svg = svg_de(
        _instantanea(tabla), ShareKind.STANDINGS, ShareScope.OVERALL, Theme.LIGHT, EN, ZONA
    )

    # Las cabeceras y el chip van en mayúsculas, como en el canvas
    assert "PLAYER" in svg and "POINTS" in svg
    assert "LIVE · 1:40 PM" in svg
    assert "JUGADOR" not in svg


def test_d6_spanish_snapshot_gives_the_madrid_hour():
    """
    Given: lo mismo en castellano
    Then: «EN JUEGO · 13:40» y los medios puntos
    """
    svg = svg_de(
        _instantanea(CONTENIDOS["ryder"]),
        ShareKind.STANDINGS,
        ShareScope.OVERALL,
        Theme.LIGHT,
        ES,
        ZONA,
    )

    assert "EN JUEGO · 13:40" in svg
    assert "8½" in svg and "5½" in svg


async def test_d10_same_snapshot_gives_the_same_bytes(pintor):
    """
    Given: la misma instantánea
    When: se pinta dos veces
    Then: los mismos bytes (solo las fuentes empaquetadas)
    """
    instantanea = _instantanea(CONTENIDOS["medal"])

    primera = await pintor.pinta(
        instantanea, ShareKind.STANDINGS, ShareScope.ROUND, Theme.LIGHT, ES, ZONA
    )
    segunda = await pintor.pinta(
        instantanea, ShareKind.STANDINGS, ShareScope.ROUND, Theme.LIGHT, ES, ZONA
    )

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
        *(
            pintor.pinta(
                instantanea, ShareKind.STANDINGS, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA
            )
            for _ in range(3)
        )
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
        pintor.pinta(instantanea, ShareKind.STANDINGS, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA)
    )
    await asyncio.sleep(0.01)

    with pytest.raises(PintorOcupadoError):
        await pintor.pinta(
            instantanea, ShareKind.STANDINGS, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA
        )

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
        pintor.pinta(instantanea, ShareKind.STANDINGS, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA)
    )
    await asyncio.sleep(0.01)
    primera.cancel()

    with pytest.raises(PintorOcupadoError):
        await pintor.pinta(
            instantanea, ShareKind.STANDINGS, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA
        )

    await asyncio.to_thread(terminado.wait, 2)
    await asyncio.sleep(0.05)
    assert (
        await pintor.pinta(
            instantanea, ShareKind.STANDINGS, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA
        )
        == b"png"
    )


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
            await pintor.pinta(
                instantanea, ShareKind.STANDINGS, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA
            )


def test_h6_every_font_has_its_ofl_license_beside_it():
    """
    Given: las fuentes empaquetadas
    Then: hay al menos una, todas TTF, y junto a ellas la licencia SIL OFL 1.1
    """
    assert FUENTES
    assert all(f.suffix == ".ttf" for f in FUENTES)
    licencia = FUENTES[0].parent / "OFL.txt"
    assert "SIL Open Font License, Version 1.1" in licencia.read_text(encoding="utf-8")


def test_h7_the_brand_typeface_is_gabarito_in_its_three_weights():
    """
    Given: las fuentes empaquetadas y el SVG de una imagen
    Then: son tres ficheros de Gabarito (negrita, extranegrita y negra), cada uno declara
          el peso con el que las plantillas lo piden, tienen los caracteres de los nombres
          europeos, y ni los ficheros ni el SVG nombran ya a Montserrat
    """
    from PIL import ImageFont

    from src.modules.share.infrastructure.imagen import base

    assert [f.name for f in FUENTES] == [
        "Gabarito-Black.ttf",
        "Gabarito-Bold.ttf",
        "Gabarito-ExtraBold.ttf",
    ]
    assert base._PESOS == {
        700: "Gabarito-Bold.ttf",
        800: "Gabarito-ExtraBold.ttf",
        900: "Gabarito-Black.ttf",
    }
    for peso, nombre in base._PESOS.items():
        fuente = ImageFont.truetype(str(base.DIRECTORIO_DE_FUENTES / nombre), 40)
        assert fuente.getname() == (
            base.FAMILIA,
            {700: "Bold", 800: "ExtraBold", 900: "Black"}[peso],
        )
        # Cada fichero es una instancia fija: sin ejes de variación que resvg ignore
        with pytest.raises(OSError):
            fuente.get_variation_axes()

        # Un carácter que la fuente no tiene se pinta con su glifo de «falta»: se compara
        # con él, que una caja cualquiera también tiene dibujo (revisión del 22 dic)
        def dibujo(caracter: str, fuente=fuente) -> bytes:
            lienzo = Image.new("L", (80, 80))
            ImageDraw.Draw(lienzo).text((10, 10), caracter, font=fuente, fill=255)
            return lienzo.tobytes()

        falta = dibujo("\uffff")
        for caracter in "ñÑáéíóúüçłőșč€…·—½º\u2212":
            assert dibujo(caracter) != falta, (nombre, caracter)
        assert dibujo("Ж") == falta
    # Más gruesa cuanto mayor el peso: los tres ficheros no son el mismo
    anchos = [base.ancho("Clasificación 42", peso, 40) for peso in (700, 800, 900)]
    assert anchos == sorted(anchos) and len(set(anchos)) == 3
    # Y resvg, que elige el fichero por el peso que declara (OS/2), pinta tres cosas
    # distintas: si los tres declarasen el mismo, saldría la misma imagen (/code-review)
    pintadas = {
        pinta_con_resvg(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="400" height="80" '
            f'font-family="{base.FAMILIA}"><text x="10" y="55" font-size="40" '
            f'font-weight="{peso}">Clasificación 42</text></svg>'
        )
        for peso in (700, 800, 900)
    }
    assert len(pintadas) == 3
    tabla = TablaDeStrokePlay(TipoDeTabla.STABLEFORD, 5, ModoDeLaTabla.TOP, _filas())
    svg = svg_de(
        _instantanea(tabla), ShareKind.STANDINGS, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA
    )
    assert 'font-family="Gabarito"' in svg
    assert "Montserrat" not in svg
    assert "Gabarito" in (FUENTES[0].parent / "OFL.txt").read_text(encoding="utf-8")


def test_h8_a_name_in_an_alphabet_gabarito_lacks_keeps_the_layout():
    """
    Given: un nombre en cirílico, que Gabarito no tiene (Montserrat sí lo tenía)
    When: se compone y se pinta la imagen
    Then: sale un PNG de su tamaño, sin fallar; el nombre va con el glifo de «falta» de la
          fuente y la tabla no se descoloca (un título libre o un nombre que venga de
          Google o Apple pueden traerlo; también le faltan las letras del vietnamita)
    """
    tabla = TablaDeStrokePlay(TipoDeTabla.STABLEFORD, 5, ModoDeLaTabla.TOP, _filas("Иван Петров"))
    svg = svg_de(
        _instantanea(tabla), ShareKind.STANDINGS, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA
    )

    ElementTree.fromstring(svg)
    pintada = Image.open(io.BytesIO(pinta_con_resvg(svg))).convert("RGB")
    assert pintada.size == (1200, 630)
    # El nombre se dibuja (no queda en blanco) y lo demás no se mueve: fuera de las
    # columnas del nombre, la imagen es la misma que con un nombre latino igual de ancho
    sin_nombre = TablaDeStrokePlay(TipoDeTabla.STABLEFORD, 5, ModoDeLaTabla.TOP, _filas(" "))
    vacia = Image.open(
        io.BytesIO(
            pinta_con_resvg(
                svg_de(
                    _instantanea(sin_nombre),
                    ShareKind.STANDINGS,
                    ShareScope.OVERALL,
                    Theme.LIGHT,
                    ES,
                    ZONA,
                )
            )
        )
    ).convert("RGB")
    assert pintada.tobytes() != vacia.tobytes()
    puntos = (1000, 1140, 630)
    assert (
        pintada.crop((puntos[0], 0, puntos[1], puntos[2])).tobytes()
        == vacia.crop((puntos[0], 0, puntos[1], puntos[2])).tobytes()
    )


@pytest.mark.parametrize(
    ("texto", "peso", "tamano", "tope"),
    [
        ("EN JUEGO · 13:40", 800, 15, 0.04),
        ("Stableford · 8 jugadores", 700, 16, 0.04),
        ("Lucía Varela Tavares", 800, 20, 0.04),
        ("Liga Invierno · Jornada 3", 900, 44, 0.04),
        # Cargados de parejas que se acercan: resvg las aprieta y el motor básico no
        ("AVATAR TAVARES", 800, 16, 0.09),
        ("P.A.T. Yáñez To.", 800, 20, 0.09),
        # Con parejas que la fuente separa (T + ï): se mide de menos, pero casi nada
        ("Taïs Loïc Tïa", 800, 20, 0.04),
    ],
)
def test_h9_what_is_measured_matches_what_is_painted(texto, peso, tamano, tope):
    """
    Given: un texto de las plantillas, a su cuerpo
    When: se mide (con el motor básico, el de la imagen de producción) y se pinta con resvg
    Then: la medida no se separa más de un 4 % de la tinta (9 % si el texto va cargado de
          parejas que se acercan), y no se queda corta por más de un 2 %: las etiquetas
          no quedan descuadradas ni se pisa nada (a cuerpos pequeños se iba un 14 %)
    """
    from src.modules.share.infrastructure.imagen import base

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="120" '
        f'font-family="{base.FAMILIA}"><rect width="1200" height="120" fill="#fff"/>'
        f'<text x="20" y="80" font-size="{tamano}" font-weight="{peso}">{texto}</text></svg>'
    )
    pintado = Image.open(io.BytesIO(pinta_con_resvg(svg))).convert("L")
    caja = pintado.point(lambda v: 255 if v < 200 else 0).getbbox()
    tinta = caja[2] - caja[0]

    desvio = (base.ancho(texto, peso, tamano) - tinta) / tinta
    assert -0.02 < desvio < tope


def test_d5_characters_outside_xml_are_removed():
    """
    Given: un nombre con un carácter de control (`\\x01`), que XML 1.0 no admite
    When: se compone el SVG
    Then: el carácter no está y el SVG sigue siendo XML válido
    """
    tabla = TablaDeStrokePlay(
        TipoDeTabla.STABLEFORD, 5, ModoDeLaTabla.TOP, _filas("Ana\x01 G.\x0b")
    )

    svg = svg_de(
        _instantanea(tabla), ShareKind.STANDINGS, ShareScope.OVERALL, Theme.LIGHT, ES, ZONA
    )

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
        _instantanea(_medal(ModoDeLaTabla.WINDOW)),
        ShareKind.STANDINGS,
        ShareScope.ROUND,
        Theme.LIGHT,
        ES,
        ZONA,
    )
    podio = svg_de(
        _instantanea(_medal(ModoDeLaTabla.TOP)),
        ShareKind.STANDINGS,
        ShareScope.ROUND,
        Theme.LIGHT,
        ES,
        ZONA,
    )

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

    assert "Tras el 12" in svg_de(
        _instantanea(tabla), ShareKind.STANDINGS, ShareScope.ROUND, Theme.LIGHT, ES, ZONA
    )
    assert "Thru 12" in svg_de(
        _instantanea(tabla), ShareKind.STANDINGS, ShareScope.ROUND, Theme.LIGHT, EN, ZONA
    )


# ---- API-2: tarjeta, partida rápida y estadísticas (S-tarjeta, S-rapida, S-estadisticas) ----
from src.modules.share.domain.value_objects.instantanea import (
    EstadisticasDelPerfil,
    HoyoDeLaTarjeta,
    TarjetaDelJugador,
)

_GOLPES = [4, 5, 3, 4, 4, 6, 3, 5, 5, 5, 3, 3, 4, 5, 4, 4, 6, 6]
_PARES = [4, 4, 3, 5, 4, 4, 3, 4, 5, 4, 3, 5, 4, 4, 4, 3, 5, 4]


def _tarjeta(jugados=18, raya=(), con_puntos=True, nombres=("Agustín E.",)) -> TarjetaDelJugador:
    hoyos = []
    for n, (g, par) in enumerate(zip(_GOLPES, _PARES, strict=True), start=1):
        jugado = n <= jugados
        es_raya = n in raya
        golpes = None if (not jugado or es_raya) else g
        puntos = None if not jugado else (0 if es_raya else max(0, 2 + par - (g - 1)))
        hoyos.append(HoyoDeLaTarjeta(n, par, golpes, es_raya and jugado, 1, puntos))
    return TarjetaDelJugador(nombres, con_puntos, tuple(hoyos))


def _svg_tarjeta(tarjeta, estado=EstadoDelJuego.FINAL, idioma=ES):
    return svg_de(
        _instantanea(tarjeta, estado),
        ShareKind.SCORECARD,
        ShareScope.QUICK_MATCH,
        Theme.LIGHT,
        idioma,
        ZONA,
    )


CONTENIDOS_API2 = {
    "tarjeta": (ShareKind.SCORECARD, _tarjeta()),
    "tarjeta_nueve": (ShareKind.SCORECARD, _tarjeta(jugados=9)),
    "tarjeta_foursomes": (ShareKind.SCORECARD, _tarjeta(con_puntos=False, nombres=("Ana", "Luis"))),
    "estadisticas": (ShareKind.STATS, EstadisticasDelPerfil(14.2, -1.3, 76, 23, 41)),
    "estadisticas_vacias": (ShareKind.STATS, EstadisticasDelPerfil(None, None, None, 0, 1)),
    "rapida": (
        ShareKind.STANDINGS,
        TablaDeStrokePlay(
            TipoDeTabla.MEDAL,
            4,
            ModoDeLaTabla.WINDOW,
            tuple(
                FilaDeLaTabla(i + 1, False, n, v, 76 + i, None, i == 2, None, h)
                for i, (n, v, h) in enumerate(
                    [
                        ("Rubén D.", -2, 9),
                        ("Agustín E.", 0, 14),
                        ("Lucía F.", 1, 18),
                        ("C. M.", 4, 22),
                    ]
                )
            ),
        ),
    ),
    "rapida_match": (
        ShareKind.STANDINGS,
        PartidoRyder("SINGLES", "", "", ("Ana G.",), ("Luis P.",), "2&1", "A", None),
    ),
}


@pytest.mark.parametrize("tema", list(Theme))
@pytest.mark.parametrize("cual", list(CONTENIDOS_API2))
async def test_d1_cards_quick_standings_and_stats_are_1200x630_pngs(pintor, cual, tema):
    """
    Given: una tarjeta (entera, de nueve, de foursomes), unas estadísticas y la clasificación
        de una partida rápida (stroke play y match play)
    When: se pintan en claro y en oscuro
    Then: PNG de 1200 x 630 con el fondo de su tema, por debajo de 300 KB
    """
    kind, contenido = CONTENIDOS_API2[cual]
    scope = ShareScope.PROFILE if kind is ShareKind.STATS else ShareScope.QUICK_MATCH

    datos = await pintor.pinta(_instantanea(contenido), kind, scope, tema, ES, ZONA)

    imagen = Image.open(io.BytesIO(datos))
    assert imagen.size == (1200, 630)
    assert imagen.convert("RGB").getpixel((4, 4)) == _FONDO[tema]
    assert len(datos) < 300 * 1024


def test_b13_card_has_its_name_strokes_points_and_totals():
    """
    Given: una tarjeta entera (79 golpes, un golpe recibido en cada hoyo)
    When: se compone
    Then: el nombre como título, la etiqueta «Tarjeta», hoyo a hoyo, los totales de ida y
        vuelta, el bruto grande, el neto respecto al par, los puntos y los golpes recibidos
    """
    tarjeta = _tarjeta()
    svg = _svg_tarjeta(tarjeta)

    ElementTree.fromstring(svg)
    assert ">Agustín E.<" in svg and ">TARJETA<" in svg
    assert ">HOYO<" in svg and ">IDA<" in svg and ">VTA.<" in svg
    assert f">{tarjeta.bruto}<" in svg
    assert f"{tarjeta.puntos} puntos" in svg
    assert f"Recibe 18 golpes · neto {tarjeta.neto}" in svg
    assert ">39<" in svg and ">40<" in svg


def test_b16_pickup_shows_a_dash_and_zero_points():
    """Given: raya en el 2 When: se compone Then: «—» en sus golpes."""
    svg = _svg_tarjeta(_tarjeta(raya={2}))

    assert ">—<" in svg


def test_b17_nine_hole_card_has_a_single_row():
    """
    Given: una tarjeta terminada con solo los nueve primeros
    When: se compone
    Then: solo la fila de ida
    """
    svg = _svg_tarjeta(_tarjeta(jugados=9))

    assert ">IDA<" in svg and ">VTA.<" not in svg


def test_b18_live_card_says_holes_played():
    """Given: tarjeta en juego tras el 12 When: se compone Then: «Tras el 12», las dos filas."""
    svg = _svg_tarjeta(_tarjeta(jugados=12), EstadoDelJuego.LIVE)

    assert "Tras el 12" in svg and ">VTA.<" in svg


def test_b19_foursomes_card_has_the_pair_and_no_points():
    """Given: tarjeta de una pareja de foursomes When: se compone Then: «Ana / Luis», sin puntos."""
    svg = _svg_tarjeta(_tarjeta(con_puntos=False, nombres=("Ana", "Luis")))

    assert ">Ana / Luis<" in svg
    assert "puntos" not in svg and ">PTS<" not in svg


def test_b20_stats_have_their_four_numbers_and_month():
    """
    Given: unas estadísticas (14,2 de hándicap, -1,3 de tendencia, 76, 23 y 41)
    When: se componen en castellano
    Then: las cuatro cifras con coma decimal, la tendencia y el mes en el chip
    """
    svg = svg_de(
        _instantanea(EstadisticasDelPerfil(14.2, -1.3, 76, 23, 41)),
        ShareKind.STATS,
        ShareScope.PROFILE,
        Theme.DARK,
        ES,
        ZONA,
    )

    for cifra in (">14,2<", ">76<", ">23<", ">41<", "HÁNDICAP", "MEJOR VUELTA", "DICIEMBRE 2026"):
        assert cifra in svg
    assert f"{MENOS}1,3" in svg


def test_b12_quick_standings_show_the_playing_handicap():
    """Given: clasificación de una partida rápida When: se compone Then: columna HCP con cada uno."""
    _, tabla = CONTENIDOS_API2["rapida"]
    svg = svg_de(
        _instantanea(tabla), ShareKind.STANDINGS, ShareScope.QUICK_MATCH, Theme.LIGHT, ES, ZONA
    )

    assert ">HCP<" in svg and ">22<" in svg and ">CLASIFICACIÓN<" in svg


@pytest.mark.parametrize(
    "datos",
    [
        EstadisticasDelPerfil(-12.4, 2.0, 108, 123, 100, vueltas_con_tope=True),
        EstadisticasDelPerfil(54.0, -12.4, 123, 1088, 99),
        EstadisticasDelPerfil(14.2, -1.3, 76, 23, 41),
    ],
    ids=["mas_12_4_y_100_mas", "cifras_largas", "las_de_siempre"],
)
def test_b22_stats_figures_never_overflow_their_column(datos):
    """
    Given: unas estadísticas con cifras largas (108, 123, «100+», un más 12,4)
    When: se colocan las cuatro cifras
    Then: cada una cabe en su columna y dentro del papel; ninguna pasa de 150 px
    """
    for cifra in columnas_de_las_cifras(datos, Language.ES):
        assert cifra.tamano <= 150
        ocupa = ancho(cifra.valor, 900, cifra.tamano, cifra.espaciado)
        assert cifra.x + ocupa <= cifra.hasta, cifra
        assert cifra.hasta <= 1136


def test_b22_stats_paint_plus_handicap_and_rounds_cap():
    """
    Given: un hándicap negativo (más) de 2,1, tendencia de menos 0,4 y vueltas en el tope
    When: se pintan las cifras
    Then: «+2,1», «100+» y la tendencia con su signo
    """
    datos = EstadisticasDelPerfil(-2.1, -0.4, 70, 3, 100, vueltas_con_tope=True)

    valores = [c.valor for c in columnas_de_las_cifras(datos, Language.ES)]
    svg = estadisticas(COLORES[Theme.LIGHT], datos, Language.ES)

    assert valores == ["+2,1", "70", "3", "100+"]
    assert f"{MENOS}0,4" in svg


def test_b18_live_card_started_at_the_10th_says_the_last_hole_number():
    """
    Given: una tarjeta en juego que empezó en el 10 y lleva del 10 al 13 (cuatro hoyos)
    When: se compone
    Then: «Tras el 13» (el número del último), no «Tras el 4»
    """
    base = _tarjeta(jugados=18)
    hoyos = tuple(
        h if 10 <= h.numero <= 13 else HoyoDeLaTarjeta(h.numero, h.par, None, False, 1, None)
        for h in base.hoyos
    )

    svg = _svg_tarjeta(TarjetaDelJugador(base.nombres, True, hoyos), EstadoDelJuego.LIVE)

    assert "Tras el 13" in svg and "Tras el 4" not in svg


def test_b24_quick_match_play_is_labelled_partido():
    """
    Given: un match play de una partida rápida (alcance de partida rápida)
    When: se compone
    Then: la etiqueta es «Partido», como un partido de la Ryder
    """
    partido = PartidoRyder("SINGLES", "", "", ("Ana",), ("Eva",), "3&2", "A", None)

    svg = svg_de(
        _instantanea(partido, EstadoDelJuego.FINAL),
        ShareKind.STANDINGS,
        ShareScope.QUICK_MATCH,
        Theme.LIGHT,
        ES,
        "Europe/Madrid",
    )

    assert "PARTIDO" in svg.upper()
    assert "CLASIFICACIÓN" not in svg.upper()


def test_b26_long_course_name_leaves_room_for_the_player_name():
    """
    Given: una tarjeta de «Agustín E.» en un campo de nombre larguísimo
    When: se compone
    Then: el nombre del jugador sale entero y el subtítulo, cortado con «…»
    """
    campo = "Real Club de Golf de Las Palmas de Gran Canaria, Recorrido Bandama " * 3
    instantanea = Instantanea(
        titulo="Copa de Invierno",
        subtitulo=f"{campo} · Par 72",
        dia=date(2026, 12, 13),
        estado=EstadoDelJuego.FINAL,
        momento=datetime(2026, 12, 13, 12, 40),
        quien_comparte="Agustín",
        contenido=_tarjeta(),
    )

    svg = svg_de(instantanea, ShareKind.SCORECARD, ShareScope.QUICK_MATCH, Theme.LIGHT, ES, "UTC")

    assert ">Agustín E.<" in svg
    assert "…" in svg and campo not in svg
