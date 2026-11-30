"""
Los rechazos de cada enlace de recuperación, en memoria (ADR-057).

Como los demás topes: un despliegue los pone a cero, pero eso no lo decide quien
abusa, y el enlace caduca a la hora. Sin `await`: cada operación es atómica en el bucle
de asyncio. Supone un solo proceso (Render: una instancia, uvicorn sin `--workers`).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from src.modules.user.application.ports.rechazos_del_enlace_port import (
    RECHAZOS_POR_ENLACE,
    IRechazosDelEnlace,
)
from src.modules.user.domain.entities.user import PASSWORD_RESET_TOKEN_LIFETIME
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


@dataclass
class _DelEnlace:
    desde: datetime
    rechazos: int = 0
    en_curso: int = 0


class RechazosDelEnlaceEnMemoria(IRechazosDelEnlace):
    """Por hash del enlace: rechazos, intentos en curso y desde cuándo."""

    def __init__(
        self,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
        tope: int = RECHAZOS_POR_ENLACE,
    ):
        """Vacío, con su reloj y su tope."""
        self._reloj = reloj
        self._tope = tope
        self._enlaces: dict[str, _DelEnlace] = {}

    def _olvida_los_caducados(self, ahora: datetime) -> None:
        caducados = [
            clave
            for clave, enlace in self._enlaces.items()
            if enlace.desde <= ahora - PASSWORD_RESET_TOKEN_LIFETIME and enlace.en_curso == 0
        ]
        for clave in caducados:
            del self._enlaces[clave]

    def reserva(self, hash_del_enlace: str) -> bool:
        """Una plaza para comparar, si entre rechazos y en curso no van ya 3."""
        ahora = self._reloj()
        self._olvida_los_caducados(ahora)
        enlace = self._enlaces.setdefault(hash_del_enlace, _DelEnlace(desde=ahora))
        if enlace.rechazos + enlace.en_curso >= self._tope:
            return False
        enlace.en_curso += 1
        return True

    def rechaza(self, hash_del_enlace: str) -> int:
        """La plaza acaba en rechazo: uno más."""
        enlace = self._enlaces.setdefault(hash_del_enlace, _DelEnlace(desde=self._reloj()))
        enlace.en_curso = max(0, enlace.en_curso - 1)
        enlace.rechazos += 1
        return enlace.rechazos

    def libera(self, hash_del_enlace: str) -> None:
        """La plaza acaba sin rechazo: libre otra vez."""
        enlace = self._enlaces.get(hash_del_enlace)
        if enlace is not None:
            enlace.en_curso = max(0, enlace.en_curso - 1)

    def reinicia(self) -> None:
        """Todo a cero (para los tests)."""
        self._enlaces.clear()


# El de la app: uno para todo el proceso
rechazos_del_enlace_de_recuperacion = RechazosDelEnlaceEnMemoria()
