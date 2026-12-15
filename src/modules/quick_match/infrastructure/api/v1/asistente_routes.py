"""
Rutas del asistente de la partida rápida para invitar por WhatsApp (ADR-067): preparar el
sitio de un invitado, confirmarlo con su nombre y barra, y borrar la partida sin empezar al
«Cancelar». Aparte de `quick_match_routes`, para no hacerlo crecer.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, Field

from src.config.dependencies import (
    get_confirm_slot_use_case,
    get_current_user,
    get_delete_pending_quick_match_use_case,
    get_prepare_slot_use_case,
)
from src.modules.golf_course.application.dtos.patron_de_barra import (
    TEE_COLOR_PATTERN,
    TEE_GENDER_PATTERN,
)
from src.modules.quick_match.application.dto.quick_match_dto import (
    ConfirmSlotRequestDTO,
    DeletePendingQuickMatchRequestDTO,
    PrepareSlotRequestDTO,
    QuickMatchResponseDTO,
)
from src.modules.quick_match.application.use_cases.confirm_slot_use_case import (
    ConfirmSlotUseCase,
)
from src.modules.quick_match.application.use_cases.delete_pending_quick_match_use_case import (
    DeletePendingQuickMatchUseCase,
)
from src.modules.quick_match.application.use_cases.prepare_slot_use_case import (
    PrepareSlotUseCase,
)
from src.modules.user.application.dto.user_dto import UserResponseDTO

router = APIRouter()


class PrepareSlotBody(BaseModel):
    """El sitio de un invitado por WhatsApp, al abrir su formulario en el asistente (ADR-067)."""

    participant_id: UUID = Field(
        ..., description="Lo genera la web: un reintento con el mismo id no crea otro."
    )
    team: str | None = Field(None, pattern="^(A|B)$", description="Solo en una por parejas.")


class ConfirmSlotBody(BaseModel):
    """Lo que se le pone al sitio al «Añadir y enviar» (ADR-067)."""

    first_name: str = Field(..., min_length=1, max_length=100)
    last_name: str | None = Field(None, min_length=1, max_length=100)
    tee_color: str = Field(..., pattern=TEE_COLOR_PATTERN, description="Obligatoria y fija.")
    tee_gender: str | None = Field(None, pattern=TEE_GENDER_PATTERN)
    team: str | None = Field(None, pattern="^(A|B)$")


@router.post(
    "/quick-matches/{quick_match_id}/participants/slot",
    response_model=QuickMatchResponseDTO,
    status_code=status.HTTP_201_CREATED,
    summary="Prepare a WhatsApp slot",
    description=(
        "Creador, sin empezar (ADR-067): guarda un sitio sin nombre ni barra (`prepared`) con "
        "el `participant_id` de la web; después la web pide su enlace (`POST /invite-links` con "
        "`personal_for`). El enlace no vale hasta confirmarlo; cerrar el formulario lo quita "
        "(DELETE del participante, que anula su enlace). Reintentar con el mismo id: 200, sin "
        "preparar otro. Solo en la del asistente (409 QUICK_MATCH_NOT_FROM_WIZARD)."
    ),
)
async def prepare_slot(
    quick_match_id: UUID,
    response: Response,
    body: PrepareSlotBody,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: PrepareSlotUseCase = Depends(get_prepare_slot_use_case),
):
    preparado = await use_case.execute(
        PrepareSlotRequestDTO(
            quick_match_id=quick_match_id,
            requester_id=current_user.id,
            participant_id=body.participant_id,
            team=body.team,
        )
    )
    # Un reintento con el mismo id devuelve la partida sin preparar otro: 200, no 201
    if not preparado.created:
        response.status_code = status.HTTP_200_OK
    return preparado.quick_match


@router.patch(
    "/quick-matches/{quick_match_id}/participants/{participant_id}/slot",
    response_model=QuickMatchResponseDTO,
    summary="Confirm a WhatsApp slot",
    description=(
        "Creador, sin empezar (ADR-067): el nombre, los apellidos (opcionales) y la barra "
        "(obligatoria y fija) del sitio; desde entonces su enlace vale. 409 SLOT_NOT_AVAILABLE "
        "si no es un hueco libre; 422 si la barra no es del campo."
    ),
)
async def confirm_slot(
    quick_match_id: UUID,
    participant_id: UUID,
    body: ConfirmSlotBody,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: ConfirmSlotUseCase = Depends(get_confirm_slot_use_case),
):
    return await use_case.execute(
        ConfirmSlotRequestDTO(
            quick_match_id=quick_match_id,
            requester_id=current_user.id,
            participant_id=participant_id,
            first_name=body.first_name,
            last_name=body.last_name,
            tee_color=body.tee_color,
            tee_gender=body.tee_gender,
            team=body.team,
        )
    )


@router.delete(
    "/quick-matches/{quick_match_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a pending quick match",
    description=(
        "Creador (ADR-067): «Cancelar» el asistente borra su partida SIN EMPEZAR entera, con "
        "sus sitios y jugadores; sus enlaces personales quedan anulados (REVOKED). 409 si ya "
        "empezó, o QUICK_MATCH_NOT_FROM_WIZARD si es otra pendiente (se cancela con /cancel); "
        "403 si no es su creador; 404 si no existe."
    ),
)
async def delete_pending_quick_match(
    quick_match_id: UUID,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: DeletePendingQuickMatchUseCase = Depends(get_delete_pending_quick_match_use_case),
):
    await use_case.execute(
        DeletePendingQuickMatchRequestDTO(
            quick_match_id=quick_match_id, requester_id=current_user.id
        )
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
