"""
El tope diario de correos de invitación por organizador, en memoria (auditoría v2, V-01).

Como el de contacto y el de avisos: en memoria, así que un despliegue lo pone a cero,
pero eso no lo decide quien abusa. Contar filas de invitaciones no valía: reabrir las
inscripciones reenvía sin crear filas, y borrar la competición borra las suyas.
Sin `await`: atómico en el bucle de asyncio. Supone un solo proceso: Render corre una
instancia y uvicorn sin `--workers` ni `WEB_CONCURRENCY` (29 nov 2026). Con más, el tope
real sería 50 por proceso y el contador tendría que ir a la base o a Redis (BE #98).
"""

from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta

from src.modules.competition.application.ports.cupo_de_correos_de_invitacion_port import (
    CORREOS_DE_INVITACION_POR_DIA,
    ICupoDeCorreosDeInvitacion,
    ReservaDeCorreo,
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

    def reserva(self, organizador: UserId) -> ReservaDeCorreo | None:
        """Reserva un correo; None si este organizador ya mandó los de hoy."""
        ahora = self._reloj()
        enviados = self._enviados.setdefault(organizador, deque())
        while enviados and enviados[0] <= ahora - UN_DIA:
            enviados.popleft()
        if len(enviados) >= self._por_dia:
            return None
        enviados.append(ahora)
        return ReservaDeCorreo(organizador, ahora)

    def devuelve(self, reserva: ReservaDeCorreo) -> None:
        """Quita esa reserva (la primera con su instante: dos iguales cuentan igual)."""
        enviados = self._enviados.get(reserva.organizador)
        if enviados and reserva.instante in enviados:
            enviados.remove(reserva.instante)

    def reinicia(self) -> None:
        """Todo a cero (para los tests)."""
        self._enviados.clear()


# El de la app: uno para todo el proceso
cupo_de_correos_de_invitacion = CupoDeCorreosDeInvitacionEnMemoria()
