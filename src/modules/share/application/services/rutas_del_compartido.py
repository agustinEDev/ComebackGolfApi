"""
Las rutas de un compartido (ADR-069): su página en la web, sus imágenes y las pantallas de la
web que abren unas estadísticas.
"""

from uuid import UUID

from src.modules.share.domain.value_objects.share_kind import Theme

# La versión de las plantillas: va en la ruta de la imagen, así que subirla (al corregir
# una plantilla) da una URL nueva y Cloudflare no sirve la de antes. 2: Gabarito (22 dic 2026)
VERSION_DE_LA_IMAGEN = 2


def url_de_la_pagina(sitio: str, referencia: str) -> str:
    """`<web>/c/<referencia>`."""
    return f"{sitio.rstrip('/')}/c/{referencia}"


def ruta_de_la_imagen(referencia: str, tema: Theme) -> str:
    """La ruta de la imagen en esta API, con la versión de la plantilla."""
    return f"/api/v1/shares/{referencia}/image/v{VERSION_DE_LA_IMAGEN}/{tema.value}.png"


def ruta_de_las_estadisticas() -> str:
    """Las estadísticas de quien mira: unas compartidas, a quien las compartió."""
    return "/stats"


def ruta_del_perfil(cuenta: UUID) -> str:
    """El perfil de una cuenta, que aplica su regla al entrar (amigo, o no)."""
    return f"/players/{cuenta}"
