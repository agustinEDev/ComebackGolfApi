"""
Las preferencias de la propia cuenta (ADR-064).

- PATCH /api/v1/users/me/preferences: el idioma («es» o «en») y la zona horaria IANA.
  Al menos uno; los que no lleguen se quedan como estaban. Devuelve los dos como quedan.

Con sesión y CSRF (como toda escritura) y con su límite. El cuerpo se valida aquí y sus
errores salen sin lo que llegó (`input`), que FastAPI repetiría en el 422: una zona
horaria dice dónde vive alguien. Tampoco va a ningún log.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import ValidationError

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

router = APIRouter()

PREFERENCIAS_QUE_NO_VALEN = (
    "Invalid preferences: language must be es or en, time_zone an IANA zone."
)


def _sin_lo_recibido(error: ValidationError) -> list[dict]:
    """
    Los errores sin nada de lo que llegó: ni el valor (`input`) ni, en un campo de más, su
    nombre, que también lo escribe quien llama (`loc` se queda en el cuerpo).
    """
    errores = error.errors(include_url=False, include_context=False, include_input=False)
    for detalle in errores:
        if detalle["type"] == "extra_forbidden":
            detalle["loc"] = ("body",)
    return [dict(d) for d in errores]


async def _cuerpo(request: Request) -> UpdatePreferencesBodyDTO:
    """El cuerpo validado; sus errores, sin lo que llegó."""
    try:
        return UpdatePreferencesBodyDTO.model_validate(await request.json())
    except ValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=_sin_lo_recibido(error),
        ) from None
    except (ValueError, RecursionError):
        # JSON mal formado o anidado hasta reventar la pila: un 422, nunca un 500
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The body must be JSON.",
        ) from None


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
    cuerpo = await _cuerpo(request)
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
