"""
La tarjeta que pintan WhatsApp y los demás rastreadores con el enlace (ADR-066).

Los rastreadores no ejecutan la web: un Worker de Cloudflare les manda `/i/<token>` aquí y
reciben una página mínima con las etiquetas Open Graph y sin un solo script. Todo lo que
viene de fuera (nombres, campos) va escapado. Con un token malo, la tarjeta genérica de Comeback
Golf: no dice si el enlace existe.
"""

from datetime import date
from html import escape

from src.modules.invite_link.application.dto.invite_link_dto import InviteLinkPreviewDTO

# La imagen de marca que sirve el front (1200 x 630), en su sitio: el mismo de la dirección
RUTA_DE_LA_IMAGEN = "/images/compartir/comebackgolf-1200x630.png"
TITULO_GENERICO = "Comeback Golf"
DESCRIPCION_GENERICA = "Torneos y partidas de golf con tus amigos."

_DIAS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def dia_corto(dia: date) -> str:
    """«Sáb 20 dic»."""
    return f"{_DIAS[dia.weekday()].capitalize()} {dia.day} {_MESES[dia.month - 1]}"


def titulo(vista: InviteLinkPreviewDTO) -> str:
    """«Agustín te invita a Copa de Invierno»; una partida sin nombre, por su campo."""
    if vista.target_name:
        destino = vista.target_name
    elif vista.course_name:
        destino = f"una partida en {vista.course_name}"
    else:
        destino = "una partida de golf"
    quien = vista.inviter_name
    return f"{quien} te invita a {destino}" if quien else f"Te invitan a {destino}"


def descripcion(vista: InviteLinkPreviewDTO) -> str:
    """«Sáb 20 dic · La Reserva»; sin nada de eso, la genérica."""
    partes = [p for p in (dia_corto(vista.date) if vista.date else None, vista.course_name) if p]
    return " · ".join(partes) or DESCRIPCION_GENERICA


def tarjeta(vista: InviteLinkPreviewDTO | None, url: str, sitio: str) -> str:
    """
    La página con sus etiquetas, todo escapado; sin vista, la genérica. La imagen, del
    mismo sitio que la dirección (la primera de FRONTEND_URL).
    """
    t = titulo(vista) if vista is not None else TITULO_GENERICO
    d = descripcion(vista) if vista is not None else DESCRIPCION_GENERICA
    imagen = f"{sitio.rstrip('/')}{RUTA_DE_LA_IMAGEN}"
    t, d, u, i = (escape(x, quote=True) for x in (t, d, url, imagen))
    return (
        "<!doctype html>\n"
        '<html lang="es"><head><meta charset="utf-8">'
        '<meta name="robots" content="noindex">'
        f"<title>{t}</title>"
        f'<meta name="description" content="{d}">'
        '<meta property="og:type" content="website">'
        '<meta property="og:site_name" content="Comeback Golf">'
        f'<meta property="og:title" content="{t}">'
        f'<meta property="og:description" content="{d}">'
        f'<meta property="og:image" content="{i}">'
        '<meta property="og:image:width" content="1200">'
        '<meta property="og:image:height" content="630">'
        f'<meta property="og:url" content="{u}">'
        '<meta name="twitter:card" content="summary_large_image">'
        f"</head><body><h1>{t}</h1><p>{d}</p></body></html>\n"
    )
