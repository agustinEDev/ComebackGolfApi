"""
La tarjeta que pintan WhatsApp y los demás robots con el enlace /c/ (ADR-068).

Como la de los enlaces de invitación (ADR-066): un Worker de Cloudflare manda aquí a los
robots, que reciben una página mínima con sus etiquetas Open Graph y ningún script, todo
escapado. Sin un compartido vivo, la genérica, que no dice si existió.

La imagen es de esta API, así que su URL absoluta sale de la petición, pero solo si su
`Host` es de uno de los dominios de la web (los de las cookies) o local: una cabecera
falsificada no puede hacer que la tarjeta apunte a otro sitio. Si no, la imagen de marca.
"""

import re
from html import escape

from src.modules.share.application.dto.share_dto import (
    EstadoDelCompartido,
    PublicShareResponseDTO,
)
from src.shared.infrastructure.http.dominio_de_las_cookies import es_de_un_dominio_permitido

RUTA_DE_LA_IMAGEN_DE_MARCA = "/images/compartir/comebackgolf-1200x630.png"
TITULO_GENERICO = "Comeback Golf"
DESCRIPCION_GENERICA = "Torneos y partidas de golf con tus amigos."
_LOCALES = frozenset({"localhost", "127.0.0.1"})
_HOST = re.compile(r"[a-z0-9.-]+(:\d+)?")


def imagen_absoluta(
    base_url: str, host: str | None, ruta: str, permitidos: list[str]
) -> str | None:
    """
    La URL absoluta de una ruta de esta API, si el `Host` es de fiar; si no, None.

    Args:
        base_url: La base de la petición (`request.base_url`), ya con https tras el proxy
        host: La cabecera Host tal como llegó
        ruta: La ruta de la imagen
        permitidos: Los dominios de la web (los de las cookies)
    """
    nombre = (host or "").strip().lower()
    # Solo un nombre de host y, si acaso, su puerto: con una barra o una arroba, nada
    if not _HOST.fullmatch(nombre):
        return None
    if not (es_de_un_dominio_permitido(nombre, permitidos) or nombre.split(":")[0] in _LOCALES):
        return None
    return f"{base_url.rstrip('/')}{ruta}"


def tarjeta(ficha: PublicShareResponseDTO | None, url: str, imagen: str | None, sitio: str) -> str:
    """La página con sus etiquetas; sin un compartido vivo, la genérica."""
    base = sitio.rstrip("/")
    de_marca = f"{base}{RUTA_DE_LA_IMAGEN_DE_MARCA}"
    if ficha is None or ficha.state is not EstadoDelCompartido.OK:
        titulo, descripcion, url, imagen = TITULO_GENERICO, DESCRIPCION_GENERICA, f"{base}/", None
    else:
        titulo = ficha.headline or TITULO_GENERICO
        descripcion = " · ".join(p for p in (ficha.label, ficha.chip) if p) or DESCRIPCION_GENERICA
    t, d, u, i = (escape(x, quote=True) for x in (titulo, descripcion, url, imagen or de_marca))
    return (
        "<!doctype html>\n"
        '<html><head><meta charset="utf-8">'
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
