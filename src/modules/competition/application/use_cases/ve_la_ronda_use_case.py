"""Caso de Uso: Si quien mira ve el torneo de una ronda, por el id de la ronda."""

from src.modules.competition.application.dto.puerta_de_la_privada_dto import (
    LaVeResponseDTO,
    VeLaRondaRequestDTO,
)
from src.modules.competition.application.services.quien_ve_la_privada import la_ve
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.user.domain.value_objects.user_id import UserId


class VeLaRondaUseCase:
    """
    La puerta de las rutas que devuelven datos de un torneo (decisión del dueño, 11 dic
    2026): `la_ve` con la regla de `quien_ve_la_privada`; sin el torneo, `False`, que se
    responde igual que si no lo viera.
    """

    def __init__(self, uow: CompetitionUnitOfWorkInterface):
        self._uow = uow

    async def execute(self, request: VeLaRondaRequestDTO) -> LaVeResponseDTO:
        async with self._uow:
            ronda = await self._uow.rounds.find_by_id(RoundId(request.round_id))
            competition = (
                await self._uow.competitions.find_by_id(ronda.competition_id)
                if ronda is not None
                else None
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
