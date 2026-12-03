"""Caso de uso: guardar el token de avisos del dispositivo de la sesión (ADR-063)."""

from collections.abc import Callable
from datetime import datetime

from src.modules.user.application.dto.push_token_dto import RegisterPushTokenRequestDTO
from src.modules.user.application.exceptions import PushDeviceNotFoundError
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.push_token import PushToken
from src.modules.user.domain.value_objects.user_device_id import UserDeviceId
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


def dispositivo_legible(device_id: str) -> UserDeviceId:
    """El id del dispositivo, o PushDeviceNotFoundError si no se puede leer."""
    try:
        return UserDeviceId.from_string(device_id)
    except (ValueError, TypeError):
        raise PushDeviceNotFoundError("Dispositivo desconocido.") from None


class RegisterPushTokenUseCase:
    """
    Deja el token como el del dispositivo de la sesión: uno por dispositivo, y un mismo
    token en un solo dispositivo (si el teléfono cambia de cuenta, deja la anterior).

    El dispositivo tiene que ser de la cuenta y estar activo: lo comprobó ya la sesión,
    pero se vuelve a mirar dentro de la transacción, por si se revocó entre medias.
    """

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._uow = uow
        self._reloj = reloj

    async def execute(self, request: RegisterPushTokenRequestDTO) -> None:
        """
        Raises:
            PushTokenInvalidoError: si el token, la plataforma o el entorno no valen
            PushDeviceNotFoundError: si el dispositivo no es de la cuenta o no está activo
        """
        token = PushToken.crear(request.platform, request.token, request.apns_environment)
        device_id = dispositivo_legible(request.device_id)
        async with self._uow:
            # Solo los activos de la cuenta: uno revocado no vuelve
            dispositivo = await self._uow.user_devices.find_by_id_and_user(
                device_id=device_id, user_id=UserId(request.user_id)
            )
            if dispositivo is None:
                raise PushDeviceNotFoundError("Dispositivo desconocido.")
            await self._uow.push_tokens.save_for_device(device_id, token, self._reloj())
