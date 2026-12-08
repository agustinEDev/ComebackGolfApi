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
    ) -> list[UserId]:
        """
        Deja `token` como EL del dispositivo: sustituye al que tuviera, y si ese mismo
        token estaba en otro dispositivo (otra cuenta en el mismo teléfono), se lo quita.
        Un token, un dispositivo. Devuelve de qué cuentas eran los dispositivos a los que
        se lo quitó (para el log de seguridad; vacía casi siempre).
        """

    @abstractmethod
    async def find_by_device(self, device_id: UserDeviceId) -> PushToken | None:
        """
        El token del dispositivo, o None si no tiene. Lo usará el envío (parte 2 de
        ADR-063), que lee los tokens de los dispositivos de cada cuenta.
        """

    @abstractmethod
    async def find_for_user(self, user_id: UserId) -> list[PushToken]:
        """Los tokens de todos los dispositivos de la cuenta (el envío los usa todos)."""

    @abstractmethod
    async def last_badges(self, user_id: UserId) -> dict[str, int]:
        """
        El último número del icono que llegó a cada dispositivo de la cuenta, por su
        token; uno nuevo, o con token nuevo, no está (lo recibe).
        """

    @abstractmethod
    async def set_last_badge(self, value: str, badge: int) -> None:
        """Apunta que ese número llegó al dispositivo de ese token."""

    @abstractmethod
    async def delete_by_value(self, value: str, invalid_since: datetime | None = None) -> int:
        """
        Quita ese token, esté en el dispositivo que esté: el proveedor dijo que ya no
        vale (APNs 410, FCM UNREGISTERED). Con `invalid_since` (el `timestamp` del 410),
        solo si se guardó antes: uno guardado después es un registro nuevo y vale.
        Devuelve cuántos quitó (0 o 1).
        """

    @abstractmethod
    async def delete_for_device(self, device_id: UserDeviceId) -> int:
        """Quita el token del dispositivo. Devuelve cuántos quitó (0 o 1)."""

    @abstractmethod
    async def delete_all_for_user(self, user_id: UserId) -> int:
        """Quita los tokens de todos los dispositivos de la cuenta. Devuelve cuántos."""

    @abstractmethod
    async def delete_for_revoked_devices(self) -> int:
        """
        Quita los tokens de los dispositivos revocados: la red de seguridad de la limpieza
        de cada hora (revocar ya quita el suyo). Uno inactivo NO: su sesión caduca a las
        24 h, pero sigue recibiendo avisos, y tocar uno lleva a entrar otra vez (decisión
        del dueño, 3 dic 2026). Devuelve cuántos.
        """
