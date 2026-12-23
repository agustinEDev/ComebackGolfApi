"""
List RFEG Candidates Use Case - Application Layer

Las fichas de la RFEG que pueden ser la del usuario, para que confirme la suya.
"""

from src.modules.user.application.dto.user_dto import RfegCandidatesResponseDTO, RfegRecordDTO
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.services.handicap_service import HandicapService
from src.modules.user.domain.value_objects.ficha_federativa import (
    PAIS_DE_LA_FEDERACION,
    FichaFederativa,
)
from src.modules.user.domain.value_objects.user_id import UserId


def a_dto(ficha: FichaFederativa) -> RfegRecordDTO:
    """La ficha, como la ve el cliente."""
    return RfegRecordDTO(
        licence=ficha.licencia,
        full_name=ficha.nombre,
        club=ficha.club,
        federation=ficha.federacion,
        handicap=ficha.handicap,
    )


class ListRfegCandidatesUseCase:
    """
    Las fichas compatibles con el nombre legal del usuario (23 dic 2026).

    A quien la RFEG tiene con otro nombre (un segundo nombre de más, un apellido
    con guion) no se le encontraba nunca, aunque su ficha viniera en la
    respuesta. Aquí se le enseñan las que pueden ser suyas; ninguna se le asigna
    hasta que la confirma (`ConfirmRfegRecordUseCase`).
    """

    def __init__(self, uow: UserUnitOfWorkInterface, handicap_service: HandicapService):
        self._uow = uow
        self._handicap_service = handicap_service

    async def execute(self, user_id: UserId) -> RfegCandidatesResponseDTO | None:
        """
        Las fichas compatibles, o None si el usuario ya no existe.

        Solo para cuentas de España: a las demás no se las busca en la RFEG.

        Raises:
            HandicapServiceUnavailableError: Si la RFEG no responde
        """
        async with self._uow:
            user = await self._uow.users.find_by_id(user_id)
        if user is None:
            return None

        pais = user.country_code.value if user.country_code else None
        if pais != PAIS_DE_LA_FEDERACION:
            return RfegCandidatesResponseDTO(candidates=[])

        fichas = await self._handicap_service.buscar_candidatos(user.get_full_name())
        return RfegCandidatesResponseDTO(candidates=[a_dto(ficha) for ficha in fichas])
