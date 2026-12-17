"""
Los textos de un compartido en el idioma de quien lo compartió (ADR-068): los de la ficha,
la tarjeta de WhatsApp, el mensaje para el ordenador y la imagen.
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from src.modules.share.domain.value_objects.instantanea import (
    EstadisticasDelPerfil,
    EstadoDelJuego,
    Instantanea,
    MarcadorRyder,
    PartidoRyder,
    TablaDeStrokePlay,
    TarjetaDelJugador,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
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
        "QUICK_MATCH": "Clasificación",
        "SCORECARD": "Tarjeta",
        "STATS": "Estadísticas",
        "titular_tarjeta": "{quien} te ha compartido la tarjeta de {jugador} en {titulo}",
        "titular_estadisticas": "{quien} te ha compartido sus estadísticas",
        "enviar_tarjeta": "Tarjeta de {jugador} en {titulo}, en Comeback Golf: {url}",
        "enviar_estadisticas": "Mis estadísticas en Comeback Golf: {url}",
        "hoyo": "Hoyo",
        "par_corto": "Par",
        "ida": "Ida",
        "vuelta": "Vta.",
        "recibe_neto": "Recibe {n} golpes · neto {neto}",
        "recibe_neto_1": "Recibe {n} golpe · neto {neto}",
        "devuelve_neto": "Devuelve {n} golpes · neto {neto}",
        "devuelve_neto_1": "Devuelve {n} golpe · neto {neto}",
        "sin_golpes_neto": "Sin golpes · neto {neto}",
        "neto_chip": "{valor} neto",
        "puntos_chip": "{valor} puntos",
        "puntos_chip_1": "{valor} punto",
        "pie_tarjeta": "Bruto {bruto} · Neto {neto}",
        "pie_stableford": " · Stableford {puntos}",
        "eagle": "Eagle",
        "birdie": "Birdie",
        "bogey": "Bogey",
        "doble_bogey": "Doble bogey",
        "handicap": "Hándicap",
        "mejor_vuelta": "Mejor vuelta",
        "birdies": "Birdies",
        "birdies_1": "Birdie",
        "vueltas": "Vueltas",
        "vueltas_1": "Vuelta",
        "tendencia": "{valor} en sus últimas vueltas",
        "pie_estadisticas": "Partidas jugadas en Comeback Golf",
        "perfil": "Perfil de jugador",
        "meses": "Enero,Febrero,Marzo,Abril,Mayo,Junio,Julio,Agosto,Septiembre,Octubre,Noviembre,Diciembre",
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
        "golpes_1": "Golpe",
        "neto": "Neto",
        "jugadores": "{n} jugadores",
        "jugadores_1": "{n} jugador",
        "repartidos": "{n} puntos repartidos",
        "repartidos_1": "{n} punto repartido",
        "ganan": "Ganan",
        "empate": "Empate",
        "tras": "Tras el {n}",
        "por_jugar": "Por jugar",
        "de": "de {n}",
        "gana": "Primero",
        "puntos_stableford": "puntos stableford",
        "puntos_stableford_1": "punto stableford",
        "golpes_neto": "{bruto} golpes · neto {neto}",
        "golpes_neto_1": "{bruto} golpe · neto {neto}",
        "par": "Par",
        "jugador_borrado": "Jugador",
    },
    _EN: {
        "OVERALL": "Overall standings",
        "ROUND": "Tee window standings",
        "RYDER_MATCH": "Match",
        "QUICK_MATCH": "Standings",
        "SCORECARD": "Scorecard",
        "STATS": "Stats",
        "titular_tarjeta": "{quien} shared {jugador}'s scorecard at {titulo} with you",
        "titular_estadisticas": "{quien} shared their stats with you",
        "enviar_tarjeta": "{jugador}'s scorecard at {titulo}, on Comeback Golf: {url}",
        "enviar_estadisticas": "My stats on Comeback Golf: {url}",
        "hoyo": "Hole",
        "par_corto": "Par",
        "ida": "Out",
        "vuelta": "In",
        "recibe_neto": "Receives {n} strokes · net {neto}",
        "recibe_neto_1": "Receives {n} stroke · net {neto}",
        "devuelve_neto": "Gives back {n} strokes · net {neto}",
        "devuelve_neto_1": "Gives back {n} stroke · net {neto}",
        "sin_golpes_neto": "No strokes · net {neto}",
        "neto_chip": "{valor} net",
        "puntos_chip": "{valor} points",
        "puntos_chip_1": "{valor} point",
        "pie_tarjeta": "Gross {bruto} · Net {neto}",
        "pie_stableford": " · Stableford {puntos}",
        "eagle": "Eagle",
        "birdie": "Birdie",
        "bogey": "Bogey",
        "doble_bogey": "Double bogey",
        "handicap": "Handicap",
        "mejor_vuelta": "Best round",
        "birdies": "Birdies",
        "birdies_1": "Birdie",
        "vueltas": "Rounds",
        "vueltas_1": "Round",
        "tendencia": "{valor} over the last rounds",
        "pie_estadisticas": "Rounds played on Comeback Golf",
        "perfil": "Player profile",
        "meses": "January,February,March,April,May,June,July,August,September,October,November,December",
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
        "golpes_1": "Stroke",
        "neto": "Net",
        "jugadores": "{n} players",
        "jugadores_1": "{n} player",
        "repartidos": "{n} points played",
        "repartidos_1": "{n} point played",
        "ganan": "Win",
        "empate": "Halved",
        "tras": "Thru {n}",
        "por_jugar": "To play",
        "de": "of {n}",
        "gana": "Leader",
        "puntos_stableford": "stableford points",
        "puntos_stableford_1": "stableford point",
        "golpes_neto": "{bruto} strokes · net {neto}",
        "golpes_neto_1": "{bruto} stroke · net {neto}",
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


def con_numero(idioma: Language, clave: str, cantidad: float | None, **datos: object) -> str:
    """
    El texto de una clave que lleva un número delante, en singular con uno (o con medio
    punto de la Ryder: «½ punto repartido») y en plural con cero, más de uno o sin número
    («— golpes»). El singular es la clave con `_1`.
    """
    singular = cantidad is not None and 0 < cantidad <= 1
    return texto(idioma, f"{clave}_1" if singular else clave, **datos)


def formato(idioma: Language, valor: str) -> str:
    """El nombre del formato de un partido; uno desconocido, tal cual."""
    return _FORMATOS[idioma].get(valor, valor)


def etiqueta(kind: ShareKind, scope: ShareScope, idioma: Language, contenido: object = None) -> str:
    """
    «Clasificación general», «Clasificación de la franja», «Tarjeta»... Un partido (de la
    Ryder o un match play de una partida rápida), «Partido»: lo dice su contenido.
    """
    if kind is not ShareKind.STANDINGS:
        return TEXTOS[idioma][kind.value]
    if isinstance(contenido, PartidoRyder):
        return TEXTOS[idioma][ShareScope.RYDER_MATCH.value]
    return TEXTOS[idioma][scope.value]


def _local(instantanea: Instantanea, zona: str) -> datetime:
    return instantanea.momento.replace(tzinfo=UTC).astimezone(ZoneInfo(zona))


def hora(instantanea: Instantanea, idioma: Language, zona: str) -> str:
    """La hora del momento en la zona de quien compartió: «13:40» o «1:40 PM»."""
    local = _local(instantanea, zona)
    if idioma is _EN:
        return (
            f"{local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < _MEDIODIA else 'PM'}"
        )
    return f"{local.hour:02d}:{local.minute:02d}"


def chip(instantanea: Instantanea, idioma: Language, zona: str) -> str:
    """«En juego · 13:40» o «Final»; unas estadísticas, su mes («Diciembre 2026»)."""
    if isinstance(instantanea.contenido, EstadisticasDelPerfil):
        local = _local(instantanea, zona)
        return f"{TEXTOS[idioma]['meses'].split(',')[local.month - 1]} {local.year}"
    estado = TEXTOS[idioma][instantanea.estado.value]
    if instantanea.estado is EstadoDelJuego.LIVE:
        return f"{estado} · {hora(instantanea, idioma, zona)}"
    return estado


def titular(instantanea: Instantanea, kind: ShareKind, scope: ShareScope, idioma: Language) -> str:
    """«Agustín te ha compartido la clasificación general de Copa de Invierno»."""
    quien, titulo = instantanea.quien_comparte, instantanea.titulo
    contenido = instantanea.contenido
    if isinstance(contenido, TarjetaDelJugador):
        return texto(
            idioma, "titular_tarjeta", quien=quien, jugador=contenido.nombre, titulo=titulo
        )
    if kind is ShareKind.STATS:
        return texto(idioma, "titular_estadisticas", quien=quien)
    if isinstance(contenido, PartidoRyder):
        return texto(idioma, "titular_partido", quien=quien, titulo=titulo)
    que = etiqueta(kind, scope, idioma)
    return texto(
        idioma,
        "titular",
        quien=quien,
        que=que[0].lower() + que[1:] if idioma is _ES else que.lower(),
        titulo=titulo,
    )


def para_enviar(
    instantanea: Instantanea, kind: ShareKind, scope: ShareScope, idioma: Language, url: str
) -> str:
    """El mensaje del ordenador (WhatsApp Web): qué es y el enlace."""
    contenido, titulo = instantanea.contenido, instantanea.titulo
    if isinstance(contenido, TarjetaDelJugador):
        return texto(idioma, "enviar_tarjeta", jugador=contenido.nombre, titulo=titulo, url=url)
    if kind is ShareKind.STATS:
        return texto(idioma, "enviar_estadisticas", url=url)
    if isinstance(contenido, PartidoRyder):
        return texto(idioma, "enviar_partido", titulo=titulo, url=url)
    return texto(idioma, "enviar", que=etiqueta(kind, scope, idioma), titulo=titulo, url=url)


def pie(instantanea: Instantanea, idioma: Language) -> str:
    """La línea de abajo de la imagen: cuántos juegan, o los puntos repartidos."""
    contenido = instantanea.contenido
    if isinstance(contenido, TablaDeStrokePlay):
        tipo = "Stableford" if contenido.tipo is TipoDeTabla.STABLEFORD else "Medal"
        jugadores = con_numero(idioma, "jugadores", contenido.jugadores, n=contenido.jugadores)
        return f"{tipo} · {jugadores}"
    if isinstance(contenido, MarcadorRyder):
        total = contenido.puntos_a + contenido.puntos_b
        return f"Ryder Cup · {con_numero(idioma, 'repartidos', total, n=puntos(total))}"
    if isinstance(contenido, TarjetaDelJugador):
        pie_ = texto(idioma, "pie_tarjeta", bruto=contenido.bruto, neto=contenido.neto)
        if contenido.puntos is not None:
            pie_ += texto(idioma, "pie_stableford", puntos=contenido.puntos)
        return pie_
    if isinstance(contenido, EstadisticasDelPerfil):
        return texto(idioma, "pie_estadisticas")
    if not contenido.equipo_a:
        return formato(idioma, contenido.formato)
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
