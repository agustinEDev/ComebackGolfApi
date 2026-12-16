"""
Las plantillas SVG de las imágenes compartidas (ADR-068), las del canvas «Sistema elegido»:
el papel con troquel y muescas (claro sobre Deep Forest, oscuro sobre Sand), el wordmark
original arriba, Montserrat y cifras enormes. 1200 x 630, lo que pinta WhatsApp.

Todo lo que viene de fuera (nombres, títulos) va escapado, y lo que no cabe se corta con
«…», midiendo con las mismas fuentes que pinta resvg (Pillow).
"""

import re
from dataclasses import dataclass
from functools import cache
from html import escape
from pathlib import Path

from PIL import ImageFont

from src.modules.share.application.textos_del_compartido import (
    al_par,
    chip,
    etiqueta,
    formato,
    pie,
    puntos,
    texto,
)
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
from src.modules.share.infrastructure.imagen import wordmark
from src.modules.user.domain.value_objects.language import Language

ANCHO, ALTO = 1200, 630
DIRECTORIO_DE_FUENTES = Path(__file__).parent / "fuentes"
_PESOS = {700: "Montserrat-Bold.ttf", 800: "Montserrat-ExtraBold.ttf", 900: "Montserrat-Black.ttf"}
LIMA = "#DDF478"
# Lo que XML 1.0 no admite (los de control, salvo tabulador y saltos): fuera, o el SVG no vale
_FUERA_DE_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
# «11th» a «20th» van con «th» aunque acaben en 1, 2 o 3
_ONCE_A_VEINTE = (10, 20)
# Un resultado de más letras («3 UP») va algo más pequeño que «2&1»
_LARGO_CORTO = 3
# La columna del nombre en la tabla: con aire tras «Puesto» (y «T13»)
_X_DEL_NOMBRE = 704
TINTA_SOBRE_LIMA = "#222D24"


@dataclass(frozen=True)
class _Colores:
    fondo: str
    papel: str
    texto: str
    suave: str
    linea: str
    tinta: str
    equipo_a: str
    equipo_b: str


_COLORES = {
    Theme.LIGHT: _Colores(
        "#222D24", "#EEE5D8", "#222D24", "#565B4F", "#222D24", "#222D24", "#2F5DB8", "#D9682B"
    ),
    Theme.DARK: _Colores(
        "#E8DDCE", "#2F3C32", "#EEE5D8", "#B7B0A2", "#A39C8E", "#E8DDCE", "#5B8DEF", "#F2994A"
    ),
}


@cache
def _fuente(peso: int, tamano: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(DIRECTORIO_DE_FUENTES / _PESOS[peso]), tamano)


def ancho(texto_: str, peso: int, tamano: int, espaciado: float = 0) -> float:
    """Lo que ocupa un texto en píxeles, con su espaciado entre letras."""
    return _fuente(peso, tamano).getlength(texto_) + espaciado * len(texto_)


def recorta(texto_: str, peso: int, tamano: int, maximo: float) -> str:
    """El texto entero si cabe; si no, cortado con «…»."""
    if ancho(texto_, peso, tamano) <= maximo:
        return texto_
    corte = texto_
    while corte and ancho(f"{corte.rstrip()}…", peso, tamano) > maximo:
        corte = corte[:-1]
    return f"{corte.rstrip()}…"


def _t(
    x: float,
    y: float,
    contenido: str,
    tamano: int,
    peso: int,
    color: str,
    ancla: str = "start",
    espaciado: float = 0,
) -> str:
    """Un texto, sin lo que XML no admite y escapado. `y` es su línea base."""
    contenido = _FUERA_DE_XML.sub("", contenido)
    extra = f' letter-spacing="{espaciado:g}"' if espaciado else ""
    return (
        f'<text x="{x:g}" y="{y:g}" font-size="{tamano}" font-weight="{peso}" fill="{color}" '
        f'text-anchor="{ancla}"{extra}>{escape(contenido)}</text>'
    )


def _papel(
    c: _Colores, instantanea: Instantanea, idioma: Language, zona: str, etiqueta: str
) -> str:
    """El papel, el wordmark, la etiqueta con su chip, el título y el pie."""
    escala = 142 / wordmark.ANCHO
    trazos = "".join(f'<path d="{d}"/>' for d in wordmark.TRAZOS)
    color_del_logo = c.texto
    texto_del_chip = chip(instantanea, idioma, zona)
    ancho_del_chip = ancho(texto_del_chip.upper(), 800, 16, 1.28) + 24
    x_del_chip = 1136 - ancho_del_chip
    subtitulo = instantanea.subtitulo or ""
    ancho_del_subtitulo = ancho(subtitulo, 700, 20) if subtitulo else 0
    titulo = recorta(instantanea.titulo, 900, 44, 1072 - ancho_del_subtitulo - 32)
    partes = [
        f'<rect width="{ANCHO}" height="{ALTO}" fill="{c.fondo}"/>',
        f'<rect x="32" y="32" width="1136" height="566" rx="20" fill="{c.papel}"/>',
        f'<circle cx="32" cy="208" r="18" fill="{c.fondo}"/>',
        f'<circle cx="1168" cy="208" r="18" fill="{c.fondo}"/>',
        f'<path d="M66 208 H1134" stroke="{c.fondo}" stroke-width="5" stroke-linecap="round" '
        'stroke-dasharray="0 14"/>',
        f'<g transform="translate(64 56) scale({escala:.5f})" fill="{color_del_logo}">{trazos}</g>',
        f'<rect x="{x_del_chip:.1f}" y="58" width="{ancho_del_chip:.1f}" height="32" rx="6" '
        f'fill="{LIMA}"/>',
        _t(x_del_chip + 12, 80, texto_del_chip.upper(), 16, 800, TINTA_SOBRE_LIMA, espaciado=1.28),
        _t(x_del_chip - 16, 80, etiqueta.upper(), 16, 800, c.texto, "end", 1.28),
        f'<rect x="64" y="116" width="1072" height="1" fill="{c.linea}"/>',
        _t(64, 188, titulo, 44, 900, c.texto, espaciado=-0.88),
        f'<rect x="64" y="540" width="1072" height="1" fill="{c.linea}"/>',
        _t(64, 574, "comebackgolf.com", 18, 700, c.texto),
        _t(1136, 574, pie(instantanea, idioma), 18, 700, c.suave, "end"),
    ]
    if subtitulo:
        partes.append(_t(1136, 184, subtitulo, 20, 700, c.suave, "end"))
    return "".join(partes)


def _marcador(c: _Colores, m: MarcadorRyder) -> str:
    """Los dos equipos con sus puntos enormes y la barra de lo repartido."""
    total = m.puntos_a + m.puntos_b
    lleno_a = 1072 * m.puntos_a / total if total else 0
    lleno_b = 1072 * m.puntos_b / total if total else 0
    return "".join(
        [
            f'<rect x="64" y="232" width="18" height="18" rx="4" fill="{c.equipo_a}"/>',
            _t(94, 249, recorta(m.equipo_a, 800, 28, 470), 28, 800, c.texto),
            _t(56, 430, puntos(m.puntos_a), 220, 900, c.texto, espaciado=-11),
            f'<rect x="600" y="232" width="1" height="210" fill="{c.linea}"/>',
            f'<rect x="640" y="232" width="18" height="18" rx="4" fill="{c.equipo_b}"/>',
            _t(670, 249, recorta(m.equipo_b, 800, 28, 466), 28, 800, c.texto),
            _t(632, 430, puntos(m.puntos_b), 220, 900, c.texto, espaciado=-11),
            f'<rect x="64.5" y="474.5" width="1071" height="11" rx="5.5" fill="none" '
            f'stroke="{c.linea}"/>',
            f'<rect x="64" y="474" width="{lleno_a:.1f}" height="12" rx="6" fill="{c.equipo_a}"/>',
            f'<rect x="{1136 - lleno_b:.1f}" y="474" width="{lleno_b:.1f}" height="12" rx="6" '
            f'fill="{c.equipo_b}"/>',
            f'<rect x="599" y="467" width="2" height="26" fill="{c.tinta}"/>',
        ]
    )


def _ordinal(puesto: int, idioma: Language) -> str:
    if idioma is Language.EN:
        sufijo = (
            "th"
            if _ONCE_A_VEINTE[0] <= puesto % 100 <= _ONCE_A_VEINTE[1]
            else {1: "st", 2: "nd", 3: "rd"}.get(puesto % 10, "th")
        )
        return f"{puesto}{sufijo}"
    return f"{puesto}.º"


def _valor(fila: FilaDeLaTabla, tipo: TipoDeTabla, idioma: Language) -> str:
    """Stableford, los puntos; Medal, el neto respecto al par, por lo que se ordena."""
    if tipo is TipoDeTabla.STABLEFORD:
        return "—" if fila.valor is None else str(fila.valor)
    return al_par(fila.valor, idioma)


def _destacado(c: _Colores, tabla: TablaDeStrokePlay, idioma: Language) -> str:
    """El bloque de la izquierda: tu puesto (ventana) o quien va primero (podio)."""
    suya = next((f for f in tabla.filas if f.resaltada), None)
    stableford = tabla.tipo is TipoDeTabla.STABLEFORD
    if tabla.modo is ModoDeLaTabla.WINDOW and suya is not None and suya.puesto is not None:
        if stableford:
            detalle = f"{_valor(suya, tabla.tipo, idioma)} {texto(idioma, 'puntos_stableford')}"
        else:
            detalle = texto(
                idioma,
                "golpes_neto",
                bruto=suya.golpes_brutos or "—",
                neto=_valor(suya, tabla.tipo, idioma),
            )
        de = texto(idioma, "de", n=tabla.jugadores)
        return "".join(
            [
                _t(56, 410, _ordinal(suya.puesto, idioma), 200, 900, c.texto, espaciado=-10),
                _t(64, 456, recorta(f"{de} · {suya.nombre}", 800, 26, 500), 26, 800, c.texto),
                _t(64, 488, detalle, 20, 700, c.suave),
            ]
        )
    primero = tabla.filas[0] if tabla.filas else None
    if primero is None:
        return ""
    unidad = (
        texto(idioma, "puntos_stableford")
        if stableford
        else f"{texto(idioma, 'neto')} · {primero.golpes_brutos or '—'} {texto(idioma, 'golpes')}"
    )
    return "".join(
        [
            _t(64, 252, texto(idioma, "gana").upper(), 15, 800, c.suave, espaciado=1.5),
            _t(64, 318, recorta(primero.nombre, 900, 56, 500), 56, 900, c.texto, espaciado=-1.1),
            _t(56, 470, _valor(primero, tabla.tipo, idioma), 160, 900, c.texto, espaciado=-8),
            _t(64, 508, unidad.upper(), 20, 800, c.texto, espaciado=1.6),
        ]
    )


def _tabla(c: _Colores, tabla: TablaDeStrokePlay, idioma: Language) -> str:
    """Las cinco filas de la derecha, con la tuya en lima."""
    stableford = tabla.tipo is TipoDeTabla.STABLEFORD
    cabecera = [
        _t(616, 245, texto(idioma, "puesto").upper(), 14, 700, c.suave, espaciado=1.4),
        _t(_X_DEL_NOMBRE, 245, texto(idioma, "jugador").upper(), 14, 700, c.suave, espaciado=1.4),
    ]
    if stableford:
        cabecera.append(
            _t(1120, 245, texto(idioma, "puntos").upper(), 14, 700, c.suave, "end", 1.4)
        )
    else:
        cabecera.append(
            _t(1020, 245, texto(idioma, "golpes").upper(), 14, 700, c.suave, "end", 1.4)
        )
        cabecera.append(_t(1120, 245, texto(idioma, "neto").upper(), 14, 700, c.suave, "end", 1.4))
    filas = []
    ancho_del_nombre = 284 if stableford else 204
    for i, fila in enumerate(tabla.filas):
        arriba = 256 + i * 52
        base = arriba + 35
        color = TINTA_SOBRE_LIMA if fila.resaltada else c.texto
        if fila.resaltada:
            filas.append(
                f'<rect x="600.75" y="{arriba + 0.75}" width="534.5" height="50.5" rx="8" '
                f'fill="{LIMA}" stroke="{c.tinta}" stroke-width="1.5"/>'
            )
        else:
            filas.append(
                f'<rect x="600" y="{arriba + 51}" width="536" height="1" fill="{c.linea}"/>'
            )
        puesto = "—" if fila.puesto is None else f"{'T' if fila.empatado else ''}{fila.puesto}"
        filas.append(
            _t(
                616,
                base,
                puesto,
                24,
                900 if fila.resaltada else 700,
                color if fila.resaltada else c.suave,
            )
        )
        # En juego, los hoyos que lleva, pequeño tras el nombre (que se corta para dejarle sitio)
        tras = texto(idioma, "tras", n=fila.tras) if fila.tras else ""
        ancho_del_tras = ancho(tras, 700, 14) + 10 if tras else 0
        peso = 800 if fila.resaltada else 700
        nombre = recorta(
            _FUERA_DE_XML.sub("", fila.nombre), peso, 24, ancho_del_nombre - ancho_del_tras
        )
        filas.append(_t(_X_DEL_NOMBRE, base, nombre, 24, peso, color))
        if tras:
            filas.append(
                _t(
                    _X_DEL_NOMBRE + ancho(nombre, peso, 24) + 10,
                    base - 2,
                    tras,
                    14,
                    700,
                    color if fila.resaltada else c.suave,
                )
            )
        if stableford:
            filas.append(
                _t(
                    1120,
                    base,
                    f"{_valor(fila, tabla.tipo, idioma)} {texto(idioma, 'pts')}",
                    26,
                    900,
                    color,
                    "end",
                )
            )
        else:
            bruto = "—" if fila.golpes_brutos is None else str(fila.golpes_brutos)
            filas.append(_t(1020, base, bruto, 22, 700, color, "end"))
            filas.append(_t(1120, base, _valor(fila, tabla.tipo, idioma), 26, 900, color, "end"))
    return "".join(cabecera + filas)


def _partido(c: _Colores, p: PartidoRyder, estado: EstadoDelJuego, idioma: Language) -> str:
    """Los jugadores de cada lado y el resultado enorme en medio."""
    final = estado is EstadoDelJuego.FINAL
    resultado = p.resultado or "AS"
    if resultado.endswith("UP"):
        resultado = f"{resultado[:-2]} UP"
    if final:
        debajo = texto(idioma, "empate") if p.ganador == "HALVED" else texto(idioma, "FINAL")
    else:
        debajo = texto(idioma, "tras", n=p.hoyos) if p.hoyos else texto(idioma, "por_jugar")
    partes = [
        f'<rect x="64" y="236" width="16" height="16" rx="4" fill="{c.equipo_a}"/>',
        _t(90, 250, recorta(p.equipo_a.upper(), 800, 15, 300), 15, 800, c.suave, espaciado=1.5),
        f'<rect x="1120" y="236" width="16" height="16" rx="4" fill="{c.equipo_b}"/>',
        _t(1110, 250, recorta(p.equipo_b.upper(), 800, 15, 300), 15, 800, c.suave, "end", 1.5),
        _t(600, 250, formato(idioma, p.formato).upper(), 15, 800, c.suave, "middle", 1.5),
        _t(
            600,
            400,
            resultado,
            150 if len(resultado) > _LARGO_CORTO else 170,
            900,
            c.texto,
            "middle",
            -7,
        ),
        _t(600, 440, debajo, 18, 700, c.suave, "middle"),
    ]
    for i, nombre in enumerate(p.jugadores_a[:2]):
        peso = 900 if p.ganador == "A" else 700
        partes.append(_t(64, 300 + i * 46, recorta(nombre, peso, 40, 340), 40, peso, c.texto))
    for i, nombre in enumerate(p.jugadores_b[:2]):
        peso = 900 if p.ganador == "B" else 700
        partes.append(
            _t(1136, 300 + i * 46, recorta(nombre, peso, 40, 340), 40, peso, c.texto, "end")
        )
    if final and p.ganador in ("A", "B"):
        ganan = texto(idioma, "ganan").upper()
        ancho_ = ancho(ganan, 900, 18, 1.08) + 24
        y = 300 + 46 * max(len(p.jugadores_a[:2]), len(p.jugadores_b[:2])) - 18
        x = 64 if p.ganador == "A" else 1136 - ancho_
        partes.append(
            f'<rect x="{x:.1f}" y="{y}" width="{ancho_:.1f}" height="32" rx="6" fill="{LIMA}"/>'
        )
        partes.append(_t(x + 12, y + 23, ganan, 18, 900, TINTA_SOBRE_LIMA, espaciado=1.08))
    return "".join(partes)


def svg_de(
    instantanea: Instantanea, scope: ShareScope, tema: Theme, idioma: Language, zona: str
) -> str:
    """El SVG entero de una instantánea, con su tema y su idioma."""
    c = _COLORES[tema]
    contenido = instantanea.contenido
    if isinstance(contenido, MarcadorRyder):
        cuerpo = _marcador(c, contenido)
    elif isinstance(contenido, PartidoRyder):
        cuerpo = _partido(c, contenido, instantanea.estado, idioma)
    else:
        cuerpo = _destacado(c, contenido, idioma) + _tabla(c, contenido, idioma)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{ANCHO}" height="{ALTO}" '
        f'viewBox="0 0 {ANCHO} {ALTO}" font-family="Montserrat">'
        f"{_papel(c, instantanea, idioma, zona, etiqueta(scope, idioma))}"
        f"{cuerpo}</svg>"
    )
