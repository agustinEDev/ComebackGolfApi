"""Caso de uso: quitar el token de avisos del dispositivo de la sesión (ADR-063)."""

from src.modules.user.application.dto.push_token_dto import (
    DeletePushTokenRequestDTO,
    DeletePushTokenResponseDTO,
)
from src.modules.user.application.exceptions import PushDeviceNotFoundError
from src.modules.user.application.services.dispositivo_de_la_sesion import dispositivo_legible
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class DeletePushTokenUseCase:
    """
    Deja el dispositivo de la sesión sin token: deja de recibir avisos. Sin token, no
    hace nada (la ruta responde 204 igual). Solo el de un dispositivo de la cuenta.
    """

    def __init__(self, uow: UserUnitOfWorkInterface):
        self._uow = uow

    async def execute(self, request: DeletePushTokenRequestDTO) -> DeletePushTokenResponseDTO:
        """Quita el token, si lo hay. Un dispositivo ajeno o ilegible no se toca."""
        try:
            device_id = dispositivo_legible(request.device_id)
        except PushDeviceNotFoundError:
            return DeletePushTokenResponseDTO(removed=False)
        async with self._uow:
            dispositivo = await self._uow.user_devices.find_by_id_and_user(
                device_id=device_id, user_id=UserId(request.user_id)
            )
            if dispositivo is None:
                return DeletePushTokenResponseDTO(removed=False)
            quitados = await self._uow.push_tokens.delete_for_device(device_id)
        return DeletePushTokenResponseDTO(removed=quitados > 0)
