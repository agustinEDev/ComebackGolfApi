"""Caso de uso: cambiar el idioma y la zona horaria de la propia cuenta (ADR-064)."""

from src.modules.user.application.dto.preferences_dto import (
    PreferencesResponseDTO,
    UpdateMyPreferencesRequestDTO,
    idioma_de,
)
from src.modules.user.domain.errors.user_errors import UserNotFoundError
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.time_zone import TimeZone
from src.modules.user.domain.value_objects.user_id import UserId


class UpdateMyPreferencesUseCase:
    """
    Cambia las preferencias que lleguen y deja las demás como estaban. Con la fila de la
    cuenta bloqueada: un borrado a la vez termina antes (y entonces no hay cuenta que
    cambiar) o espera a este.
    """

    def __init__(self, uow: UserUnitOfWorkInterface):
        self._uow = uow

    async def execute(
        self, user_id: str, request: UpdateMyPreferencesRequestDTO
    ) -> PreferencesResponseDTO:
        """
        Args:
            user_id: La cuenta de la sesión (nunca del cuerpo)
            request: Lo que cambia

        Raises:
            InvalidLanguageError: Si el idioma no es «es» ni «en»
            InvalidTimeZoneError: Si `zoneinfo` no conoce la zona
            ValueError: Si no llega ninguna de las dos (lo dice la entidad)
            UserNotFoundError: Si la cuenta no existe o está borrada (anonimizada)
        """
        language = idioma_de(request.language)
        time_zone = TimeZone(request.time_zone) if request.time_zone is not None else None
        async with self._uow:
            user = await self._uow.users.find_by_id_for_update(UserId(user_id))
            if user is None or user.is_anonymized:
                raise UserNotFoundError("User not found")
            user.update_preferences(language=language, time_zone=time_zone)
            await self._uow.users.save(user)
        return PreferencesResponseDTO(
            language=user.language.value if user.language else None,
            time_zone=user.time_zone.value if user.time_zone else None,
        )
