"""
Las últimas imágenes pintadas, en memoria del proceso (ADR-068): un robot o un navegador
que repite antes de que Cloudflare la tenga no hace pintar otra vez. Pocas y de las más
recientes (LRU); se pierden al reiniciar, y no pasa nada.
"""

from collections import OrderedDict

TOPE = 64
# (huella, tema, versión de la plantilla, revisión de la instantánea)
Clave = tuple[str, str, int, int]


class CacheDeImagenes:
    """Por clave (huella, tema, versión, revisión): los bytes del PNG."""

    def __init__(self, tope: int = TOPE):
        self._tope = tope
        self._imagenes: OrderedDict[Clave, bytes] = OrderedDict()

    def lee(self, clave: Clave) -> bytes | None:
        """La imagen si está (y pasa a ser la más reciente)."""
        datos = self._imagenes.get(clave)
        if datos is not None:
            self._imagenes.move_to_end(clave)
        return datos

    def guarda(self, clave: Clave, datos: bytes) -> None:
        """La guarda; si ya hay `tope`, se va la que lleva más sin pedirse."""
        self._imagenes[clave] = datos
        self._imagenes.move_to_end(clave)
        while len(self._imagenes) > self._tope:
            self._imagenes.popitem(last=False)
