"""Las rutas públicas de un compartido (ADR-068): su página en la web y sus imágenes."""

from src.modules.share.domain.value_objects.share_kind import Theme

# La versión de las plantillas: va en la ruta de la imagen, así que subirla (al corregir
# una plantilla) da una URL nueva y Cloudflare no sirve la de antes
VERSION_DE_LA_IMAGEN = 1


def url_de_la_pagina(sitio: str, referencia: str) -> str:
    """`<web>/c/<referencia>`."""
    return f"{sitio.rstrip('/')}/c/{referencia}"


def ruta_de_la_imagen(referencia: str, tema: Theme) -> str:
    """La ruta de la imagen en esta API, con la versión de la plantilla."""
    return f"/api/v1/shares/{referencia}/image/v{VERSION_DE_LA_IMAGEN}/{tema.value}.png"
