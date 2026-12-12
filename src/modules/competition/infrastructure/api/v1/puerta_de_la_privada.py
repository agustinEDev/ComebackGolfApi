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

from src.config.dependencies import (
    get_current_user,
    get_ve_la_competicion_use_case,
    get_ve_la_inscripcion_use_case,
    get_ve_la_ronda_use_case,
)
from src.modules.competition.application.dto.puerta_de_la_privada_dto import (
    VeLaCompeticionRequestDTO,
    VeLaInscripcionRequestDTO,
    VeLaRondaRequestDTO,
)
from src.modules.competition.application.use_cases.ve_la_competicion_use_case import (
    VeLaCompeticionUseCase,
)
from src.modules.competition.application.use_cases.ve_la_inscripcion_use_case import (
    VeLaInscripcionUseCase,
)
from src.modules.competition.application.use_cases.ve_la_ronda_use_case import VeLaRondaUseCase
from src.modules.competition.infrastructure.api.v1.correo_de_quien_mira import (
    correo_de_quien_mira,
)
from src.modules.user.application.dto.user_dto import UserResponseDTO


def _no_existe(que: str, id_: UUID) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{que} {id_} not found")


def _quien(current_user: UserResponseDTO) -> dict:
    return {
        "viewer_id": current_user.id,
        "viewer_is_admin": current_user.is_admin,
        "viewer_email": correo_de_quien_mira(current_user),
    }


async def la_competicion_se_ve(
    competition_id: UUID,
    current_user: UserResponseDTO = Depends(get_current_user),
    puerta: VeLaCompeticionUseCase = Depends(get_ve_la_competicion_use_case),
) -> None:
    """Las rutas por el id del torneo: el 404 de la ficha."""
    vista = await puerta.execute(
        VeLaCompeticionRequestDTO(competition_id=competition_id, **_quien(current_user))
    )
    if not vista.la_ve:
        raise _no_existe("Competition", competition_id)


async def la_ronda_se_ve(
    round_id: UUID,
    current_user: UserResponseDTO = Depends(get_current_user),
    puerta: VeLaRondaUseCase = Depends(get_ve_la_ronda_use_case),
) -> None:
    """Las rutas por el id de una ronda: la de su torneo."""
    vista = await puerta.execute(VeLaRondaRequestDTO(round_id=round_id, **_quien(current_user)))
    if not vista.la_ve:
        raise _no_existe("Round", round_id)


async def la_inscripcion_se_ve(
    enrollment_id: UUID,
    current_user: UserResponseDTO = Depends(get_current_user),
    puerta: VeLaInscripcionUseCase = Depends(get_ve_la_inscripcion_use_case),
) -> None:
    """Las rutas por el id de una inscripción: la de su torneo."""
    vista = await puerta.execute(
        VeLaInscripcionRequestDTO(enrollment_id=enrollment_id, **_quien(current_user))
    )
    if not vista.la_ve:
        raise _no_existe("Enrollment", enrollment_id)
