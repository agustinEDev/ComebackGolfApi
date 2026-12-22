"""
El pintor de las imágenes compartidas (ADR-069): la plantilla SVG pintada a PNG con resvg,
sin navegador. Solo con las fuentes empaquetadas (Gabarito, SIL OFL 1.1, con su licencia
al lado) y sin las del sistema: la misma imagen en el CI, en local y en Render.

Pintar cuesta CPU: como mucho dos a la vez, en un hilo aparte, con un tope para esperar
hueco (Cloudflare y la caché del proceso sirven las repeticiones). Si pasa de 300 KB, el
tope de WhatsApp, se reduce a una paleta.

resvg-py NO suelta el GIL mientras pinta (medido el 16 dic 2026: unos 40 ms por imagen;
cuatro en hilos tardan lo mismo que en serie, y el hilo principal avanza a una cuarta parte).
Dos hilos no pintan en paralelo, y mientras pinta el bucle de la API va más lento. No se
pasa a procesos: un pool en la instancia pequeña de Render cuesta un proceso residente más
(memoria) y no está medido allí; con 40 ms por imagen y las cachés delante, el hilo basta.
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
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.share.infrastructure.imagen.plantillas import (
    DIRECTORIO_DE_FUENTES,
    FAMILIA,
    svg_de,
)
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
            font_family=FAMILIA,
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
    """
    Pinta en un hilo, como mucho `concurrentes` a la vez. El tope de tiempo es solo para
    ESPERAR un hueco; el hueco se suelta cuando el hilo acaba de verdad, aunque quien lo
    pidió ya se haya ido (cancelar la espera no para el hilo, que sigue usando la CPU).
    """

    def __init__(
        self,
        pintar: Callable[[str], bytes] = pinta_con_resvg,
        concurrentes: int = CONCURRENTES,
        tope_s: float = TOPE_S,
    ):
        self._pintar = pintar
        self._huecos = asyncio.Semaphore(concurrentes)
        self._tope_s = tope_s

    def _suelta(self, hilo: asyncio.Future) -> None:
        """Al acabar el hilo: el hueco, y su error leído (si nadie lo esperaba ya)."""
        self._huecos.release()
        if not hilo.cancelled():
            hilo.exception()

    async def pinta(
        self,
        instantanea: Instantanea,
        kind: ShareKind,
        scope: ShareScope,
        tema: Theme,
        idioma: Language,
        zona: str,
    ) -> bytes:
        svg = svg_de(instantanea, kind, scope, tema, idioma, zona)
        try:
            await asyncio.wait_for(self._huecos.acquire(), self._tope_s)
        except TimeoutError as error:
            raise PintorOcupadoError("No slot to paint the image in time") from error
        hilo = asyncio.get_running_loop().run_in_executor(None, self._pintar, svg)
        hilo.add_done_callback(self._suelta)
        try:
            # El escudo: si cancelan esta espera, el hilo sigue y suelta el hueco al acabar
            return await asyncio.shield(hilo)
        except Exception as error:
            raise PintorOcupadoError("The image could not be painted") from error
