"""Los tokens de avisos en memoria, para los tests unitarios (ADR-063)."""

from datetime import datetime

from src.modules.user.domain.repositories.push_token_repository_interface import (
    PushTokenRepositoryInterface,
)
from src.modules.user.domain.value_objects.push_token import PushToken
from src.modules.user.domain.value_objects.user_device_id import UserDeviceId
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.in_memory.in_memory_user_device_repository import (
    InMemoryUserDeviceRepository,
)


class InMemoryPushTokenRepository(PushTokenRepositoryInterface):
    """
    Uno por dispositivo, como la tabla. Conoce los dispositivos para hacer lo que en la
    base de datos hace la clave ajena: el de un dispositivo que ya no existe no cuenta
    (la cascada), y los de una cuenta son los de sus dispositivos.
    """

    def __init__(self, devices: InMemoryUserDeviceRepository):
        self._devices = devices
        self._tokens: dict[UserDeviceId, PushToken] = {}
        self.updated_at: dict[UserDeviceId, datetime] = {}
        self.numeros: dict[str, int] = {}

    async def save_for_device(
        self, device_id: UserDeviceId, token: PushToken, now: datetime
    ) -> list[UserId]:
        de_quien = []
        for otro in [d for d, t in self._tokens.items() if t.value == token.value]:
            del self._tokens[otro]
            if otro != device_id and (device := await self._devices.find_by_id(otro)):
                de_quien.append(device.user_id)
        self._tokens[device_id] = token
        self.updated_at[device_id] = now
        # Un token guardado (nuevo o el mismo otra vez) recibe el número
        self.numeros.pop(token.value, None)
        return de_quien

    async def find_by_device(self, device_id: UserDeviceId) -> PushToken | None:
        if await self._devices.find_by_id(device_id) is None:
            return None
        return self._tokens.get(device_id)

    async def find_for_user(self, user_id: UserId) -> list[PushToken]:
        suyos = []
        for device_id, token in self._tokens.items():
            device = await self._devices.find_by_id(device_id)
            # Solo los de dispositivos activos, como en la base de datos
            if device is not None and device.user_id == user_id and device.is_active:
                suyos.append(token)
        return suyos

    async def last_badges(self, user_id: UserId) -> dict[str, int]:
        return {
            t.value: self.numeros[t.value]
            for t in await self.find_for_user(user_id)
            if t.value in self.numeros
        }

    async def set_last_badge(self, value: str, badge: int) -> None:
        if any(t.value == value for t in self._tokens.values()):
            self.numeros[value] = badge

    async def delete_by_value(self, value: str, invalid_since: datetime | None = None) -> int:
        quitar = [
            d
            for d, t in self._tokens.items()
            if t.value == value and (invalid_since is None or self.updated_at[d] < invalid_since)
        ]
        for device_id in quitar:
            del self._tokens[device_id]
        return len(quitar)

    async def delete_for_device(self, device_id: UserDeviceId) -> int:
        return 1 if self._tokens.pop(device_id, None) is not None else 0

    async def delete_for_revoked_devices(self) -> int:
        revocados = []
        for device_id in self._tokens:
            device = await self._devices.find_by_id(device_id)
            if device is None or not device.is_active:
                revocados.append(device_id)
        for device_id in revocados:
            del self._tokens[device_id]
        return len(revocados)

    async def delete_all_for_user(self, user_id: UserId) -> int:
        suyos = []
        for device_id in self._tokens:
            device = await self._devices.find_by_id(device_id)
            if device is not None and device.user_id == user_id:
                suyos.append(device_id)
        for device_id in suyos:
            del self._tokens[device_id]
        return len(suyos)
