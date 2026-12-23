"""
Declare Not Federated Use Case - Application Layer

«No estoy federado»: el usuario apaga el aviso fijo de su ficha de la RFEG.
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


class DeclareNotFederatedUseCase:
    """
    Apaga el aviso «Confirma tu ficha federativa» (ADR-070, 23 dic 2026).

    Un español que no está federado no aparecerá nunca en la RFEG, y el refresco de
    cada día le volvería a encender el aviso. Con esto se queda apagado hasta que
    cambie su nombre o pulse él «Actualizar desde RFEG». No toca su hándicap ni su
    ficha, y no pregunta a la RFEG.
    """

    def __init__(self, uow: UserUnitOfWorkInterface, buzon: IBuzonDeAvisos = SIN_AVISOS):
        self._uow = uow
        # El aviso encendido cuenta en el número del icono (ADR-063)
        self._buzon = buzon

    async def execute(self, user_id: UserId) -> UserResponseDTO | None:
        """Apaga el aviso; None si el usuario ya no existe."""
        async with self._uow:
            user = await self._uow.users.find_by_id_for_update(user_id)
            if user is None:
                return None
            pedia_atencion = user.handicap_pide_atencion
            user.declara_no_federado()
            await self._uow.users.save(user)
            await self._buzon.encola(numero_si_cambia_lo_del_handicap(user, pedia_atencion))
        return UserResponseDTO.model_validate(user)
