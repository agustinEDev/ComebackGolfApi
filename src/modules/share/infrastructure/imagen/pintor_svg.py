"""
El pintor de las imágenes compartidas (ADR-068): la plantilla SVG pintada a PNG con resvg,
sin navegador. Solo con las fuentes empaquetadas (Montserrat, SIL OFL 1.1, con su licencia
al lado) y sin las del sistema: la misma imagen en el CI, en local y en Render.

Pintar cuesta CPU: como mucho dos a la vez, en un hilo aparte para no parar el bucle de la
API, y con un tope de tiempo (Cloudflare sirve las repeticiones). Si pasa de 300 KB, el
tope de WhatsApp, se reduce a una paleta.
"""

import asyncio
import io
from collections.abc import Callable
from pathlib import Path

import resvg_py
from PIL import Image

from src.modules.share.application.exceptions import PintorOcupadoError
from src.modules.share.application.ports.servicios_port import IPintorDeImagenes
from src.modules.share.domain.value_objects.instantanea import Instantanea
from src.modules.share.domain.value_objects.share_kind import ShareScope, Theme
from src.modules.share.infrastructure.imagen.plantillas import DIRECTORIO_DE_FUENTES, svg_de
from src.modules.user.domain.value_objects.language import Language

FUENTES: tuple[Path, ...] = tuple(sorted(DIRECTORIO_DE_FUENTES.glob("*.ttf")))
TAMANO_MAXIMO = 300 * 1024
CONCURRENTES = 2
TOPE_S = 3.0


def pinta_con_resvg(svg: str) -> bytes:
    """El SVG en PNG, con las fuentes empaquetadas y ninguna del sistema."""
    png = bytes(
        resvg_py.svg_to_bytes(
            svg_string=svg,
            skip_system_fonts=True,
            font_files=[str(f) for f in FUENTES],
            font_family="Montserrat",
        )
    )
    if len(png) <= TAMANO_MAXIMO:
        return png
    salida = io.BytesIO()
    Image.open(io.BytesIO(png)).convert("RGB").quantize(colors=256).save(
        salida, format="PNG", optimize=True
    )
    return salida.getvalue()


class PintorSvg(IPintorDeImagenes):
    """Pinta con un semáforo y un tope de tiempo."""

    def __init__(
        self,
        pintar: Callable[[str], bytes] = pinta_con_resvg,
        concurrentes: int = CONCURRENTES,
        tope_s: float = TOPE_S,
    ):
        self._pintar = pintar
        self._huecos = asyncio.Semaphore(concurrentes)
        self._tope_s = tope_s

    async def pinta(
        self,
        instantanea: Instantanea,
        scope: ShareScope,
        tema: Theme,
        idioma: Language,
        zona: str,
    ) -> bytes:
        svg = svg_de(instantanea, scope, tema, idioma, zona)
        try:
            async with asyncio.timeout(self._tope_s):
                async with self._huecos:
                    return await asyncio.to_thread(self._pintar, svg)
        except TimeoutError as error:
            raise PintorOcupadoError("The image could not be painted in time") from error
