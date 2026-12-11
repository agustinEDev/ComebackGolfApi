"""Caso de Uso: si quien mira ve un torneo privado por su id, o lo que cuelga de él."""

from src.modules.competition.application.services.quien_ve_la_privada import la_ve
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.user.domain.value_objects.user_id import UserId


class PuertaDeLaPrivadaUseCase:
    """
    La puerta de las rutas que devuelven datos de un torneo por su id, o por el de una de
    sus rondas o inscripciones (decisión del dueño, 11 dic 2026): `True` si lo ve
    (`quien_ve_la_privada.la_ve`); `False` si no, o si no existe, que se responden igual.
    """

    def __init__(self, uow: CompetitionUnitOfWorkInterface):
        self._uow = uow

    async def de_la_competicion(
        self,
        competition_id: CompetitionId,
        quien: UserId,
        *,
        es_admin: bool = False,
        email: str | None = None,
    ) -> bool:
        async with self._uow:
            competition = await self._uow.competitions.find_by_id(competition_id)
            return await self._la_ve(competition, quien, es_admin, email)

    async def de_la_ronda(
        self, round_id: RoundId, quien: UserId, *, es_admin: bool = False, email: str | None = None
    ) -> bool:
        async with self._uow:
            ronda = await self._uow.rounds.find_by_id(round_id)
            if ronda is None:
                return False
            competition = await self._uow.competitions.find_by_id(ronda.competition_id)
            return await self._la_ve(competition, quien, es_admin, email)

    async def de_la_inscripcion(
        self,
        enrollment_id: EnrollmentId,
        quien: UserId,
        *,
        es_admin: bool = False,
        email: str | None = None,
    ) -> bool:
        async with self._uow:
            inscripcion = await self._uow.enrollments.find_by_id(enrollment_id)
            if inscripcion is None:
                return False
            competition = await self._uow.competitions.find_by_id(inscripcion.competition_id)
            return await self._la_ve(competition, quien, es_admin, email)

    async def _la_ve(
        self, competition: Competition | None, quien: UserId, es_admin: bool, email: str | None
    ) -> bool:
        if competition is None:
            return False
        return await la_ve(self._uow, competition, quien, es_admin=es_admin, email=email)
