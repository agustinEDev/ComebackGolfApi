"""
El tope diario de correos de invitación por organizador, en memoria (auditoría v2, V-01).

Como el de contacto y el de avisos: en memoria, así que un despliegue lo pone a cero,
pero eso no lo decide quien abusa. Contar filas de invitaciones no valía: reabrir las
inscripciones reenvía sin crear filas, y borrar la competición borra las suyas.
Sin `await`: atómico en el bucle de asyncio, con un solo proceso (Render, 29 nov 2026).
"""

from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta

from src.modules.competition.application.ports.cupo_de_correos_de_invitacion_port import (
    CORREOS_DE_INVITACION_POR_DIA,
    ICupoDeCorreosDeInvitacion,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

UN_DIA = timedelta(hours=24)


class CupoDeCorreosDeInvitacionEnMemoria(ICupoDeCorreosDeInvitacion):
    """Los correos de invitación de cada organizador en las últimas 24 horas."""

    def __init__(
        self,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
        por_dia: int = CORREOS_DE_INVITACION_POR_DIA,
    ):
        """El tope, vacío, con su reloj y su límite."""
        self._reloj = reloj
        self._por_dia = por_dia
        self._enviados: dict[UserId, deque[datetime]] = {}

    def reserva(self, organizador: UserId) -> bool:
        """Reserva un correo; False si este organizador ya mandó los de hoy."""
        ahora = self._reloj()
        enviados = self._enviados.setdefault(organizador, deque())
        while enviados and enviados[0] <= ahora - UN_DIA:
            enviados.popleft()
        if len(enviados) >= self._por_dia:
            return False
        enviados.append(ahora)
        return True

    def devuelve(self, organizador: UserId) -> None:
        """Devuelve el último reservado de este organizador, que no salió."""
        enviados = self._enviados.get(organizador)
        if enviados:
            enviados.pop()

    def reinicia(self) -> None:
        """Todo a cero (para los tests)."""
        self._enviados.clear()


# El de la app: uno para todo el proceso
cupo_de_correos_de_invitacion = CupoDeCorreosDeInvitacionEnMemoria()
