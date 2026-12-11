"""
La puerta de los datos de un torneo privado por su id (decisión del dueño, 11 dic 2026):
a quien no lo ve, el mismo 404 que si no existiera, para no revelarlo. Va en las rutas
como dependencia (`dependencies=[Depends(...)]`), antes de su caso de uso.

Lo jugado (clasificaciones y partidas) no pasa por aquí: tiene su regla y su 403
PRIVATE_COMPETITION, con la llave de la Actividad (`lo_jugado_de_una_privada`). La vista
previa del enlace y su tarjeta tampoco: son públicas a propósito (ADR-066).
"""

from uuid import UUID

from fastapi import Depends, HTTPException, status

from src.config.dependencies import get_current_user, get_puerta_de_la_privada_use_case
from src.modules.competition.application.use_cases.puerta_de_la_privada_use_case import (
    PuertaDeLaPrivadaUseCase,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.competition.infrastructure.api.v1.correo_de_quien_mira import (
    correo_de_quien_mira,
)
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.domain.value_objects.user_id import UserId


def _no_existe(que: str, id_: UUID) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{que} {id_} not found")


async def la_competicion_se_ve(
    competition_id: UUID,
    current_user: UserResponseDTO = Depends(get_current_user),
    puerta: PuertaDeLaPrivadaUseCase = Depends(get_puerta_de_la_privada_use_case),
) -> None:
    """Las rutas por el id del torneo: el 404 de la ficha."""
    if not await puerta.de_la_competicion(
        CompetitionId(competition_id),
        UserId(str(current_user.id)),
        es_admin=current_user.is_admin,
        email=correo_de_quien_mira(current_user),
    ):
        raise _no_existe("Competition", competition_id)


async def la_ronda_se_ve(
    round_id: UUID,
    current_user: UserResponseDTO = Depends(get_current_user),
    puerta: PuertaDeLaPrivadaUseCase = Depends(get_puerta_de_la_privada_use_case),
) -> None:
    """Las rutas por el id de una ronda: la de su torneo."""
    if not await puerta.de_la_ronda(
        RoundId(round_id),
        UserId(str(current_user.id)),
        es_admin=current_user.is_admin,
        email=correo_de_quien_mira(current_user),
    ):
        raise _no_existe("Round", round_id)


async def la_inscripcion_se_ve(
    enrollment_id: UUID,
    current_user: UserResponseDTO = Depends(get_current_user),
    puerta: PuertaDeLaPrivadaUseCase = Depends(get_puerta_de_la_privada_use_case),
) -> None:
    """Las rutas por el id de una inscripción: la de su torneo."""
    if not await puerta.de_la_inscripcion(
        EnrollmentId(enrollment_id),
        UserId(str(current_user.id)),
        es_admin=current_user.is_admin,
        email=correo_de_quien_mira(current_user),
    ):
        raise _no_existe("Enrollment", enrollment_id)
