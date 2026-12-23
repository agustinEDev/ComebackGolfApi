"""
Unlink RFEG Record Use Case - Application Layer

«No soy yo»: el usuario deja de tener confirmada una ficha de la RFEG.
"""

from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class UnlinkRfegRecordUseCase:
    """
    Olvida la ficha federativa confirmada (23 dic 2026).

    El hándicap que tuviera se queda como está: lo corregirá el siguiente
    refresco por nombre, otra ficha que confirme o él mismo a mano. No pregunta
    a la RFEG.
    """

    def __init__(self, uow: UserUnitOfWorkInterface):
        self._uow = uow

    async def execute(self, user_id: UserId) -> UserResponseDTO | None:
        """Desvincula la ficha; None si el usuario ya no existe. Sin ficha, no cambia nada."""
        async with self._uow:
            user = await self._uow.users.find_by_id_for_update(user_id)
            if user is None:
                return None
            user.desvincula_ficha_federativa()
            await self._uow.users.save(user)
        return UserResponseDTO.model_validate(user)
