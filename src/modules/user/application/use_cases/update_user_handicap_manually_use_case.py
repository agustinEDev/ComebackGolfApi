"""
Update User Handicap Manually Use Case - Application Layer

Caso de uso para actualizar el hándicap de un usuario manualmente,
sin consultar servicios externos.
"""

from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.application.services.numero_del_handicap import (
    numero_si_cambia_lo_del_handicap,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class UpdateUserHandicapManuallyUseCase:
    """
    Caso de uso para actualizar el hándicap de un usuario manualmente.

    Este caso de uso NO consulta servicios externos (RFEG).
    Es útil para:
    - Correcciones manuales por parte de administradores
    - Actualización de hándicaps de jugadores no federados
    - Ajustes temporales para competiciones específicas

    El flujo es:
    1. Buscar el usuario en el repositorio
    2. Actualizar el hándicap con el valor proporcionado
    3. Persistir los cambios
    """

    def __init__(self, uow: UserUnitOfWorkInterface, buzon: IBuzonDeAvisos = SIN_AVISOS):
        """
        Inicializa el caso de uso con sus dependencias.

        Args:
            uow: Unit of Work para gestionar transacciones
        """
        self._uow = uow
        # El hándicap que falta cuenta en el número del icono (ADR-063)
        self._buzon = buzon

    async def execute(self, user_id: UserId, handicap_value: float) -> UserResponseDTO | None:
        """
        Actualiza el hándicap de un usuario con un valor manual.

        Args:
            user_id: ID del usuario a actualizar
            handicap_value: Nuevo valor del hándicap

        Returns:
            DTO del usuario actualizado o None si no existe

        Raises:
            ValueError: Si el hándicap no está en el rango válido (-10.0 a 54.0)
        """
        async with self._uow:
            # 1. Obtener el usuario
            user = await self._uow.users.find_by_id_for_update(user_id)
            if not user:
                return None

            # 2. Actualizar hándicap (el método update_handicap ya valida el rango)
            pedia_atencion = user.handicap_pide_atencion
            user.update_handicap(handicap_value)

            # 3. Persistir cambios
            await self._uow.users.save(user)
            await self._buzon.encola(numero_si_cambia_lo_del_handicap(user, pedia_atencion))

            # El context manager (__aexit__) hace commit automático y publica eventos

        return UserResponseDTO.model_validate(user)
