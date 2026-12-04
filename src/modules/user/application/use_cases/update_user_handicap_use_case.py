"""
Update User Handicap Use Case - Application Layer

Caso de uso para actualizar el hándicap de un usuario individual.
"""

from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.application.ports.handicap_de_la_rfeg_port import (
    IHandicapEncontradoEnLaRfeg,
)
from src.modules.user.application.services.handicap_de_la_rfeg import avisar_de_la_rfeg
from src.modules.user.application.services.numero_del_handicap import numero_si_cambia_el_hueco
from src.modules.user.domain.errors.handicap_errors import (
    HandicapNotFoundError,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.services.handicap_service import HandicapService
from src.modules.user.domain.value_objects.user_id import UserId


class UpdateUserHandicapUseCase:
    """
    Caso de uso para actualizar el hándicap de un usuario.

    Este caso de uso es reutilizable en diferentes contextos:
    - Registro inicial de usuario
    - Actualización manual
    - Actualización masiva antes de competiciones
    - Actualización antes de iniciar partidos

    El flujo es:
    1. Buscar el usuario en el repositorio
    2. Consultar el hándicap en el servicio externo
    3. Actualizar el usuario
    4. Persistir los cambios
    """

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        handicap_service: HandicapService,
        al_encontrarlo: IHandicapEncontradoEnLaRfeg | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        """
        Inicializa el caso de uso con sus dependencias.

        Args:
            uow: Unit of Work para gestionar transacciones
            handicap_service: Servicio para buscar hándicaps
        """
        self._uow = uow
        # El hándicap que falta cuenta en el número del icono (ADR-063)
        self._buzon = buzon
        self._handicap_service = handicap_service
        # Si la RFEG lo da, sus competiciones cerradas se enteran (D4, 16 nov 2026)
        self._al_encontrarlo = al_encontrarlo

    async def execute(
        self, user_id: UserId, manual_handicap: float | None = None
    ) -> UserResponseDTO | None:
        """
        Busca y actualiza el hándicap de un usuario.

        Args:
            user_id: ID del usuario a actualizar
            manual_handicap: Hándicap manual opcional. Se usa si RFEG no devuelve resultado.

        Returns:
            DTO del usuario actualizado o None si el usuario no existe

        Raises:
            HandicapNotFoundError: Si no se encuentra el hándicap en RFEG y no se proporciona manual_handicap
            HandicapServiceUnavailableError: Si el servicio RFEG no está disponible
        """
        async with self._uow:
            # 1. Obtener el usuario
            user = await self._uow.users.find_by_id(user_id)
            if not user:
                return None

            # 2. Buscar hándicap usando el servicio
            handicap_value = await self._handicap_service.search_handicap(user.get_full_name())

            de_la_rfeg = handicap_value
            # 3. Si no se encontró en RFEG, usar hándicap manual si fue proporcionado
            if handicap_value is None:
                if manual_handicap is not None:
                    handicap_value = manual_handicap
                else:
                    # Si no se encontró y no hay manual_handicap, lanzar error
                    raise HandicapNotFoundError(
                        f"No se encontró hándicap en RFEG para '{user.get_full_name()}'. "
                        f"Verifica que el nombre esté correcto o proporciona un hándicap manual."
                    )

            # 4. Actualizar el hándicap
            tenia_handicap = user.handicap is not None
            user.update_handicap(handicap_value)

            # 5. Persistir cambios
            await self._uow.users.save(user)
            await self._buzon.encola(numero_si_cambia_el_hueco(user, tenia_handicap))

            # El context manager (__aexit__) hace commit automático y publica eventos

        # Solo lo que dio la RFEG: el manual no cuenta como actualizado (D1)
        if de_la_rfeg is not None:
            await avisar_de_la_rfeg(self._al_encontrarlo, user_id, de_la_rfeg)
        return UserResponseDTO.model_validate(user)
