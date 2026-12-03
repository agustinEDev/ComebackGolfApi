"""Caso de uso: guardar el token de avisos del dispositivo de la sesión (ADR-063)."""

from collections.abc import Callable
from datetime import datetime

from src.modules.user.application.dto.push_token_dto import (
    RegisterPushTokenRequestDTO,
    RegisterPushTokenResponseDTO,
)
from src.modules.user.application.exceptions import (
    PushDeviceNotFoundError,
    PushPlatformUnavailableError,
)
from src.modules.user.application.services.dispositivo_de_la_sesion import dispositivo_legible
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.push_token import PushPlatform, PushToken
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


class RegisterPushTokenUseCase:
    """
    Deja el token como el del dispositivo de la sesión: uno por dispositivo, y un mismo
    token en un solo dispositivo (si el teléfono cambia de cuenta, deja la anterior).

    El dispositivo tiene que ser de la cuenta y estar activo: lo comprobó ya la sesión,
    pero se vuelve a mirar dentro de la transacción con su fila bloqueada, como el cierre
    de sesión y la revocación: uno a la vez termina antes (y se lleva este token) o espera.

    Solo de una plataforma con su proveedor configurado (`plataformas`).
    """

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        plataformas: frozenset[PushPlatform] = frozenset(PushPlatform),
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._uow = uow
        self._plataformas = plataformas
        self._reloj = reloj

    async def execute(self, request: RegisterPushTokenRequestDTO) -> RegisterPushTokenResponseDTO:
        """
        Raises:
            PushTokenInvalidoError: si el token, la plataforma o el entorno no valen
            PushDeviceNotFoundError: si el dispositivo no es de la cuenta o no está activo
            PushPlatformUnavailableError: si su plataforma no tiene proveedor configurado
        """
        token = PushToken.crear(request.platform, request.token, request.apns_environment)
        if token.platform not in self._plataformas:
            raise PushPlatformUnavailableError("Sin proveedor para esa plataforma.")
        device_id = dispositivo_legible(request.device_id)
        async with self._uow:
            # Con su fila bloqueada; solo uno activo de la cuenta: uno revocado no vuelve
            dispositivo = await self._uow.user_devices.find_by_id_for_update(device_id)
            if (
                dispositivo is None
                or dispositivo.user_id != UserId(request.user_id)
                or not dispositivo.is_active
                # Un cierre de sesión (o un cambio de contraseña) a la vez ya quitó el
                # token: un acceso de antes del cierre no lo vuelve a poner
                or not dispositivo.admite_el_acceso(request.access_issued_at)
            ):
                raise PushDeviceNotFoundError("Dispositivo desconocido.")
            await self._uow.push_tokens.save_for_device(device_id, token, self._reloj())
        return RegisterPushTokenResponseDTO(device_id=str(device_id.value))
