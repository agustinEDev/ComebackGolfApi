"""Caso de Uso: Si quien mira ve un torneo privado por su id (y uno público, siempre)."""

from src.modules.competition.application.dto.puerta_de_la_privada_dto import (
    LaVeResponseDTO,
    VeLaCompeticionRequestDTO,
)
from src.modules.competition.application.services.quien_ve_la_privada import la_ve
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.user.domain.value_objects.user_id import UserId


class VeLaCompeticionUseCase:
    """
    La puerta de las rutas que devuelven datos de un torneo (decisión del dueño, 11 dic
    2026): `la_ve` con la regla de `quien_ve_la_privada`; sin el torneo, `False`, que se
    responde igual que si no lo viera.
    """

    def __init__(self, uow: CompetitionUnitOfWorkInterface):
        self._uow = uow

    async def execute(self, request: VeLaCompeticionRequestDTO) -> LaVeResponseDTO:
        async with self._uow:
            competition = await self._uow.competitions.find_by_id(
                CompetitionId(request.competition_id)
            )
            if competition is None:
                return LaVeResponseDTO(la_ve=False)
            return LaVeResponseDTO(
                la_ve=await la_ve(
                    self._uow,
                    competition,
                    UserId(request.viewer_id),
                    es_admin=request.viewer_is_admin,
                    email=request.viewer_email,
                )
            )
