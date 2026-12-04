"""
Las preferencias de la propia cuenta (ADR-064).

- PATCH /api/v1/users/me/preferences: el idioma («es» o «en») y la zona horaria IANA.
  Al menos uno; los que no lleguen se quedan como estaban. Devuelve los dos como quedan.

Con sesión y CSRF (como toda escritura) y con su límite. El cuerpo se valida con
`cuerpo_validado` y sus errores salen sin lo que llegó (`input`), que FastAPI repetiría en
el 422: una zona horaria dice dónde vive alguien. Tampoco va a ningún log.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status

from src.config.dependencies import get_current_user, get_update_my_preferences_use_case
from src.config.rate_limit import PREFERENCES_LIMIT, limiter
from src.modules.user.application.dto.preferences_dto import (
    PreferencesResponseDTO,
    UpdateMyPreferencesRequestDTO,
    UpdatePreferencesBodyDTO,
)
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.use_cases.update_my_preferences_use_case import (
    UpdateMyPreferencesUseCase,
)
from src.modules.user.domain.errors.user_errors import UserNotFoundError
from src.modules.user.infrastructure.api.cuerpo_validado import cuerpo_validado

router = APIRouter()

PREFERENCIAS_QUE_NO_VALEN = (
    "Invalid preferences: language must be es or en, time_zone an IANA zone."
)


@router.patch(
    "/me/preferences",
    response_model=PreferencesResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Update my language and time zone",
    description=(
        "Stores the language (`es` or `en`) and/or the IANA time zone of the current user. "
        "At least one is required; the one not sent is kept. Returns both as they are now. "
        "They are used for push notifications (texts and quiet hours). A zone unknown to "
        "the server is ignored when a valid language comes with it; alone it is a 422, as "
        "is a language other than es/en, never echoing the input."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": UpdatePreferencesBodyDTO.model_json_schema()}
            },
        }
    },
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "No preference, an unsupported language or an unknown time zone."
        }
    },
)
@limiter.limit(PREFERENCES_LIMIT)
async def update_my_preferences(
    request: Request,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: UpdateMyPreferencesUseCase = Depends(get_update_my_preferences_use_case),
) -> PreferencesResponseDTO:
    """Cambia las preferencias de la cuenta de la sesión."""
    cuerpo = await cuerpo_validado(UpdatePreferencesBodyDTO, request)
    try:
        return await use_case.execute(
            UpdateMyPreferencesRequestDTO(
                user_id=str(current_user.id),
                language=cuerpo.language,
                time_zone=cuerpo.time_zone,
            )
        )
    except UserNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        ) from None
    except ValueError:
        # El cuerpo ya se validó: solo si el dominio dice otra cosa. Sin repetir lo recibido
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=PREFERENCIAS_QUE_NO_VALEN
        ) from None
