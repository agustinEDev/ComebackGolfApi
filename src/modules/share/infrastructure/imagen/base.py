"""
Lo común de las plantillas SVG de las imágenes compartidas (ADR-069): los colores de cada
tema, las fuentes y cómo se mide y se escribe un texto (sin lo que XML no admite, escapado y
cortado con «…» si no cabe), y el papel con troquel y muescas del canvas «Sistema elegido».
"""

import re
from dataclasses import dataclass
from functools import cache
from html import escape
from pathlib import Path

from PIL import ImageFont

from src.modules.share.application.textos_del_compartido import (
    chip,
    pie,
)
from src.modules.share.domain.value_objects.instantanea import (
    Instantanea,
)
from src.modules.share.domain.value_objects.share_kind import Theme
from src.modules.share.infrastructure.imagen import wordmark
from src.modules.user.domain.value_objects.language import Language

ANCHO, ALTO = 1200, 630
# Lo más que ocupa el subtítulo de la cabecera: deja al título más de la mitad del papel
_ANCHO_DEL_SUBTITULO = 440
DIRECTORIO_DE_FUENTES = Path(__file__).parent / "fuentes"
# La familia que declaran los ficheros: si el SVG pidiera otra, resvg pintaría sin texto
FAMILIA = "Gabarito"
# Gabarito (22 dic 2026), en tres instancias fijas sacadas de la variable oficial
# (google/fonts, ofl/gabarito) con fontTools. Pesa más que la Montserrat de antes al mismo
# número, así que cada una baja un punto (650, 750 y 850), como en la web, y declara el peso
# con el que las plantillas la piden
_PESOS = {700: "Gabarito-Bold.ttf", 800: "Gabarito-ExtraBold.ttf", 900: "Gabarito-Black.ttf"}
LIMA = "#DDF478"
# Lo que XML 1.0 no admite (los de control, salvo tabulador y saltos): fuera, o el SVG no vale
FUERA_DE_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
TINTA_SOBRE_LIMA = "#222D24"


@dataclass(frozen=True)
class Colores:
    fondo: str
    papel: str
    texto: str
    suave: str
    linea: str
    tinta: str
    equipo_a: str
    equipo_b: str
    # La cabecera de la tarjeta (fila de los hoyos) y su texto
    cabeza: str
    texto_cabeza: str


COLORES = {
    Theme.LIGHT: Colores(
        "#222D24",
        "#EEE5D8",
        "#222D24",
        "#565B4F",
        "#222D24",
        "#222D24",
        "#2F5DB8",
        "#D9682B",
        "#222D24",
        "#E8DDCE",
    ),
    Theme.DARK: Colores(
        "#E8DDCE",
        "#2F3C32",
        "#EEE5D8",
        "#B7B0A2",
        "#A39C8E",
        "#E8DDCE",
        "#5B8DEF",
        "#F2994A",
        "#3A463C",
        "#EEE5D8",
    ),
}


# Se mide a un cuerpo grande y se escala. A cuerpos pequeños el motor básico de Pillow
# redondea el avance de cada letra a píxeles enteros (Gabarito trae instrucciones de ajuste)
# y medía hasta un 14 % de más; con el otro motor (raqm) no, pero solo está donde hay
# FriBiDi: en el Mac sí y en la imagen de producción no. Con el básico fijado y el cuerpo
# grande mide igual en todas partes. El básico no aplica el interletraje por parejas (GPOS)
# y resvg sí: un texto corriente queda a menos de un 4 % de lo que se pinta, y uno cargado
# de parejas que se acercan (AV, Ta, P.) hasta un 9 % de más. Al revés pasa poco: la fuente
# separa unas pocas parejas (una T, V, W o f seguida de ï) y ahí se mide de menos, alrededor
# de 2 px por pareja a cuerpo 24; un nombre con una o dos no lo nota. Lo mismo pasaba con la
# fuente anterior. Medir con el interletraje de verdad queda pendiente, junto con la fuente
# de reserva. Una letra que Gabarito no tiene (cirílico) se mide con el ancho del glifo de
# «falta»
_CUERPO_DE_MEDIDA = 1000


@cache
def _fuente(peso: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(
        str(DIRECTORIO_DE_FUENTES / _PESOS[peso]),
        _CUERPO_DE_MEDIDA,
        layout_engine=ImageFont.Layout.BASIC,
    )


def ancho(texto_: str, peso: int, tamano: int, espaciado: float = 0) -> float:
    """Lo que ocupa un texto en píxeles, con su espaciado entre letras."""
    medido = _fuente(peso).getlength(texto_) * tamano / _CUERPO_DE_MEDIDA
    return medido + espaciado * len(texto_)


def recorta(texto_: str, peso: int, tamano: int, maximo: float) -> str:
    """El texto entero si cabe; si no, cortado con «…»."""
    if ancho(texto_, peso, tamano) <= maximo:
        return texto_
    corte = texto_
    while corte and ancho(f"{corte.rstrip()}…", peso, tamano) > maximo:
        corte = corte[:-1]
    return f"{corte.rstrip()}…"


def t(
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
    contenido = FUERA_DE_XML.sub("", contenido)
    extra = f' letter-spacing="{espaciado:g}"' if espaciado else ""
    return (
        f'<text x="{x:g}" y="{y:g}" font-size="{tamano}" font-weight="{peso}" fill="{color}" '
        f'text-anchor="{ancla}"{extra}>{escape(contenido)}</text>'
    )


def papel(
    c: Colores,
    instantanea: Instantanea,
    idioma: Language,
    zona: str,
    etiqueta: str,
    titulo: str | None = None,
    subtitulo: str | None = None,
) -> str:
    """
    El papel, el wordmark, la etiqueta con su chip, el título y el pie. `titulo` y
    `subtitulo`, si llegan, en lugar de los de la instantánea (la tarjeta lleva el jugador).
    """
    escala = 142 / wordmark.ANCHO
    trazos = "".join(f'<path d="{d}"/>' for d in wordmark.TRAZOS)
    color_del_logo = c.texto
    texto_del_chip = chip(instantanea, idioma, zona)
    ancho_del_chip = ancho(texto_del_chip.upper(), 800, 16, 1.28) + 24
    x_del_chip = 1136 - ancho_del_chip
    subtitulo = (subtitulo if subtitulo is not None else instantanea.subtitulo) or ""
    # El subtítulo (un campo de nombre larguísimo) no se come el título: en la tarjeta, el
    # nombre del jugador
    subtitulo = recorta(subtitulo, 700, 20, _ANCHO_DEL_SUBTITULO) if subtitulo else ""
    ancho_del_subtitulo = ancho(subtitulo, 700, 20) if subtitulo else 0
    titulo = recorta(titulo or instantanea.titulo, 900, 44, 1072 - ancho_del_subtitulo - 32)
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
        t(x_del_chip + 12, 80, texto_del_chip.upper(), 16, 800, TINTA_SOBRE_LIMA, espaciado=1.28),
        t(x_del_chip - 16, 80, etiqueta.upper(), 16, 800, c.texto, "end", 1.28),
        f'<rect x="64" y="116" width="1072" height="1" fill="{c.linea}"/>',
        t(64, 188, titulo, 44, 900, c.texto, espaciado=-0.88),
        f'<rect x="64" y="540" width="1072" height="1" fill="{c.linea}"/>',
        t(64, 574, "comebackgolf.com", 18, 700, c.texto),
        t(1136, 574, pie(instantanea, idioma), 18, 700, c.suave, "end"),
    ]
    if subtitulo:
        partes.append(t(1136, 184, subtitulo, 20, 700, c.suave, "end"))
    return "".join(partes)
