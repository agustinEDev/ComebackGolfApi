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
from src.modules.user.domain.value_objects.time_zone import InvalidTimeZoneError, TimeZone
from src.modules.user.domain.value_objects.user_id import UserId


class UpdateMyPreferencesUseCase:
    """
    Cambia las preferencias que lleguen y deja las demás como estaban. Con la fila de la
    cuenta bloqueada: un borrado a la vez termina antes (y entonces no hay cuenta que
    cambiar) o espera a este.
    """

    def __init__(self, uow: UserUnitOfWorkInterface):
        self._uow = uow

    async def execute(self, request: UpdateMyPreferencesRequestDTO) -> PreferencesResponseDTO:
        """
        Una zona que `zoneinfo` no conoce no hace perder el idioma que llega con ella: se
        ignora y el idioma se guarda. Sola, es un error (ADR-064).

        Raises:
            InvalidLanguageError: Si el idioma no es «es» ni «en»
            InvalidTimeZoneError: Si la zona es lo único que llega y no se conoce
            ValueError: Si no llega ninguna de las dos (lo dice la entidad)
            UserNotFoundError: Si la cuenta no existe o está borrada (anonimizada)
        """
        language = idioma_de(request.language)
        time_zone = self._zona(request.time_zone, con_idioma=language is not None)
        async with self._uow:
            user = await self._uow.users.find_by_id_for_update(UserId(request.user_id))
            if user is None or user.is_anonymized:
                raise UserNotFoundError("User not found")
            user.update_preferences(language=language, time_zone=time_zone)
            await self._uow.users.save(user)
        return PreferencesResponseDTO(
            language=user.language.value if user.language else None,
            time_zone=user.time_zone.value if user.time_zone else None,
        )

    @staticmethod
    def _zona(nombre: str | None, *, con_idioma: bool) -> TimeZone | None:
        """La zona; una desconocida, None si llega con un idioma (si no, el error)."""
        if nombre is None:
            return None
        try:
            return TimeZone(nombre)
        except InvalidTimeZoneError:
            if con_idioma:
                return None
            raise
