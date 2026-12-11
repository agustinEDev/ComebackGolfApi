"""Caso de Uso: Si quien mira ve el torneo de una inscripción, por el id de la inscripción."""

from src.modules.competition.application.dto.puerta_de_la_privada_dto import (
    LaVeResponseDTO,
    VeLaInscripcionRequestDTO,
)
from src.modules.competition.application.services.quien_ve_la_privada import la_ve
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.user.domain.value_objects.user_id import UserId


class VeLaInscripcionUseCase:
    """
    La puerta de las rutas que devuelven datos de un torneo (decisión del dueño, 11 dic
    2026): `la_ve` con la regla de `quien_ve_la_privada`; sin el torneo, `False`, que se
    responde igual que si no lo viera.
    """

    def __init__(self, uow: CompetitionUnitOfWorkInterface):
        self._uow = uow

    async def execute(self, request: VeLaInscripcionRequestDTO) -> LaVeResponseDTO:
        async with self._uow:
            inscripcion = await self._uow.enrollments.find_by_id(
                EnrollmentId(request.enrollment_id)
            )
            competition = (
                await self._uow.competitions.find_by_id(inscripcion.competition_id)
                if inscripcion is not None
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
