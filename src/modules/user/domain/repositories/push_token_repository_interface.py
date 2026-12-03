"""
Los tokens de avisos de los dispositivos (ADR-063): uno por dispositivo como mucho.

El token cuelga del dispositivo (`user_devices`), no de la cuenta: cerrar sesión o
revocar ESE dispositivo quita el suyo, y borrar el dispositivo (la cuenta, la purga de
los que no se usan) se lo lleva en cascada.
"""

from abc import ABC, abstractmethod
from datetime import datetime

from ..value_objects.push_token import PushToken
from ..value_objects.user_device_id import UserDeviceId
from ..value_objects.user_id import UserId


class PushTokenRepositoryInterface(ABC):
    """Guardar, leer y quitar el token de un dispositivo, en la transacción abierta."""

    @abstractmethod
    async def save_for_device(
        self, device_id: UserDeviceId, token: PushToken, now: datetime
    ) -> None:
        """
        Deja `token` como EL del dispositivo: sustituye al que tuviera, y si ese mismo
        token estaba en otro dispositivo (otra cuenta en el mismo teléfono), se lo quita.
        Un token, un dispositivo.
        """

    @abstractmethod
    async def find_by_device(self, device_id: UserDeviceId) -> PushToken | None:
        """El token del dispositivo, o None si no tiene."""

    @abstractmethod
    async def delete_for_device(self, device_id: UserDeviceId) -> int:
        """Quita el token del dispositivo. Devuelve cuántos quitó (0 o 1)."""

    @abstractmethod
    async def delete_all_for_user(self, user_id: UserId) -> int:
        """Quita los tokens de todos los dispositivos de la cuenta. Devuelve cuántos."""

    @abstractmethod
    async def delete_for_devices_without_session(self, last_used_before: datetime) -> int:
        """
        Quita los tokens de los dispositivos sin sesión: revocados, o sin usar desde antes
        de `last_used_before` (su sesión caducó por inactividad). Devuelve cuántos.
        """
