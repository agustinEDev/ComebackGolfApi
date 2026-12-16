"""
Los textos de un compartido en el idioma de quien lo compartió (ADR-068): los de la ficha,
la tarjeta de WhatsApp, el mensaje para el ordenador y la imagen.
"""

from datetime import UTC
from zoneinfo import ZoneInfo

from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    Instantanea,
    MarcadorRyder,
    TablaDeStrokePlay,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareScope
from src.modules.user.domain.value_objects.language import Language

_ES, _EN = Language.ES, Language.EN
# Medio punto de la Ryder (un partido empatado)
_MEDIO = 0.5
_MEDIODIA = 12
# El signo menos tipográfico, el de las cifras del golf
_MENOS = "\u2212"

TEXTOS: dict[Language, dict[str, str]] = {
    _ES: {
        "OVERALL": "Clasificación general",
        "ROUND": "Clasificación de la franja",
        "RYDER_MATCH": "Partido",
        "LIVE": "En juego",
        "FINAL": "Final",
        "titular": "{quien} te ha compartido la {que} de {titulo}",
        "titular_partido": "{quien} te ha compartido un partido de {titulo}",
        "enviar": "{que} de {titulo} en Comeback Golf: {url}",
        "enviar_partido": "Partido de {titulo} en Comeback Golf: {url}",
        "puesto": "Puesto",
        "jugador": "Jugador",
        "puntos": "Puntos",
        "pts": "pts",
        "golpes": "Golpes",
        "neto": "Neto",
        "jugadores": "{n} jugadores",
        "repartidos": "{n} puntos repartidos",
        "ganan": "Ganan",
        "empate": "Empate",
        "tras": "Tras el {n}",
        "por_jugar": "Por jugar",
        "de": "de {n}",
        "gana": "Primero",
        "puntos_stableford": "puntos stableford",
        "golpes_neto": "{bruto} golpes · neto {neto}",
        "par": "Par",
        "jugador_borrado": "Jugador",
    },
    _EN: {
        "OVERALL": "Overall standings",
        "ROUND": "Tee window standings",
        "RYDER_MATCH": "Match",
        "LIVE": "Live",
        "FINAL": "Final",
        "titular": "{quien} shared the {que} of {titulo} with you",
        "titular_partido": "{quien} shared a match of {titulo} with you",
        "enviar": "{que} of {titulo} on Comeback Golf: {url}",
        "enviar_partido": "A match of {titulo} on Comeback Golf: {url}",
        "puesto": "Pos.",
        "jugador": "Player",
        "puntos": "Points",
        "pts": "pts",
        "golpes": "Strokes",
        "neto": "Net",
        "jugadores": "{n} players",
        "repartidos": "{n} points played",
        "ganan": "Win",
        "empate": "Halved",
        "tras": "Thru {n}",
        "por_jugar": "To play",
        "de": "of {n}",
        "gana": "Leader",
        "puntos_stableford": "stableford points",
        "golpes_neto": "{bruto} strokes · net {neto}",
        "par": "E",
        "jugador_borrado": "Player",
    },
}

_FORMATOS = {
    _ES: {"SINGLES": "Individual", "FOURBALL": "Fourball", "FOURSOMES": "Foursomes"},
    _EN: {"SINGLES": "Singles", "FOURBALL": "Fourball", "FOURSOMES": "Foursomes"},
}


def texto(idioma: Language, clave: str, **datos: object) -> str:
    """El texto de esa clave en ese idioma, con sus datos."""
    return TEXTOS[idioma][clave].format(**datos)


def formato(idioma: Language, valor: str) -> str:
    """El nombre del formato de un partido; uno desconocido, tal cual."""
    return _FORMATOS[idioma].get(valor, valor)


def etiqueta(scope: ShareScope, idioma: Language) -> str:
    """«Clasificación general», «Clasificación de la franja», «Partido»."""
    return TEXTOS[idioma][scope.value]


def hora(instantanea: Instantanea, idioma: Language, zona: str) -> str:
    """La hora del momento en la zona de quien compartió: «13:40» o «1:40 PM»."""
    local = instantanea.momento.replace(tzinfo=UTC).astimezone(ZoneInfo(zona))
    if idioma is _EN:
        return (
            f"{local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < _MEDIODIA else 'PM'}"
        )
    return f"{local.hour:02d}:{local.minute:02d}"


def chip(instantanea: Instantanea, idioma: Language, zona: str) -> str:
    """«En juego · 13:40» o «Final»."""
    estado = TEXTOS[idioma][instantanea.estado.value]
    if instantanea.estado is EstadoDelJuego.LIVE:
        return f"{estado} · {hora(instantanea, idioma, zona)}"
    return estado


def titular(instantanea: Instantanea, scope: ShareScope, idioma: Language) -> str:
    """«Agustín te ha compartido la clasificación general de Copa de Invierno»."""
    if scope is ShareScope.RYDER_MATCH:
        return texto(
            idioma, "titular_partido", quien=instantanea.quien_comparte, titulo=instantanea.titulo
        )
    que = etiqueta(scope, idioma)
    return texto(
        idioma,
        "titular",
        quien=instantanea.quien_comparte,
        que=que[0].lower() + que[1:] if idioma is _ES else que.lower(),
        titulo=instantanea.titulo,
    )


def para_enviar(instantanea: Instantanea, scope: ShareScope, idioma: Language, url: str) -> str:
    """El mensaje del ordenador (WhatsApp Web): qué es y el enlace."""
    if scope is ShareScope.RYDER_MATCH:
        return texto(idioma, "enviar_partido", titulo=instantanea.titulo, url=url)
    return texto(idioma, "enviar", que=etiqueta(scope, idioma), titulo=instantanea.titulo, url=url)


def pie(instantanea: Instantanea, idioma: Language) -> str:
    """La línea de abajo de la imagen: cuántos juegan, o los puntos repartidos."""
    contenido = instantanea.contenido
    if isinstance(contenido, TablaDeStrokePlay):
        tipo = "Stableford" if contenido.tipo is TipoDeTabla.STABLEFORD else "Medal"
        return f"{tipo} · {texto(idioma, 'jugadores', n=contenido.jugadores)}"
    if isinstance(contenido, MarcadorRyder):
        repartidos = puntos(contenido.puntos_a + contenido.puntos_b)
        return f"Ryder Cup · {texto(idioma, 'repartidos', n=repartidos)}"
    return f"Ryder Cup · {formato(idioma, contenido.formato)}"


def puntos(valor: float) -> str:
    """«8½», «14», «½»: los medios puntos de la Ryder."""
    entero = int(valor)
    medio = valor - entero >= _MEDIO
    if medio:
        return f"{entero}½" if entero else "½"
    return str(entero)


def al_par(valor: int | None, idioma: Language) -> str:
    """El neto respecto al par, por lo que se ordena el Medal: «-3» (con el signo menos
    tipográfico), «+2», «Par» («E» en inglés)."""
    if valor is None:
        return "—"
    if valor == 0:
        return TEXTOS[idioma]["par"]
    return f"+{valor}" if valor > 0 else f"{_MENOS}{-valor}"
