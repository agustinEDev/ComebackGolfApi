"""
Los rechazos de cada enlace de recuperación, en memoria (ADR-057).

Como los demás topes: un despliegue los pone a cero, pero eso no lo decide quien
abusa, y el enlace caduca a la hora. Sin `await`: atómico en el bucle de asyncio.
Supone un solo proceso (Render: una instancia, uvicorn sin `--workers`).
"""

from collections.abc import Callable
from datetime import datetime

from src.modules.user.application.ports.rechazos_del_enlace_port import IRechazosDelEnlace
from src.modules.user.domain.entities.user import PASSWORD_RESET_TOKEN_LIFETIME
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


class RechazosDelEnlaceEnMemoria(IRechazosDelEnlace):
    """Por hash del enlace: cuántos rechazos lleva y desde cuándo."""

    def __init__(self, reloj: Callable[[], datetime] = ahora_utc_sin_zona):
        """Vacío, con su reloj."""
        self._reloj = reloj
        self._rechazos: dict[str, tuple[int, datetime]] = {}

    def apunta(self, hash_del_enlace: str) -> int:
        """Apunta uno y devuelve los que lleva; lo de enlaces ya caducados se olvida."""
        ahora = self._reloj()
        caducados = [
            clave
            for clave, (_, desde) in self._rechazos.items()
            if desde <= ahora - PASSWORD_RESET_TOKEN_LIFETIME
        ]
        for clave in caducados:
            del self._rechazos[clave]
        cuantos, desde = self._rechazos.get(hash_del_enlace, (0, ahora))
        self._rechazos[hash_del_enlace] = (cuantos + 1, desde)
        return cuantos + 1

    def reinicia(self) -> None:
        """Todo a cero (para los tests)."""
        self._rechazos.clear()


# El de la app: uno para todo el proceso
rechazos_del_enlace_de_recuperacion = RechazosDelEnlaceEnMemoria()
