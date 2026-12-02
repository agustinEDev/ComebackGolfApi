"""
Admin Panel Routes - API Layer.

Endpoints exclusivos de administrador para gestionar usuarios y consultar
estadisticas globales de la plataforma. Todos los endpoints requieren
autenticacion + require_admin().
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from src.config.dependencies import (
    get_admin_delete_user_use_case,
    get_admin_list_users_use_case,
    get_admin_set_user_active_use_case,
    get_admin_update_user_use_case,
    get_current_user,
    get_get_admin_stats_use_case,
)
from src.config.settings import settings
from src.modules.user.application.dto.account_deletion_dto import (
    AccountInActiveCompetitionResponseDTO,
)
from src.modules.user.application.dto.admin_dto import (
    AdminListUsersRequestDTO,
    AdminListUsersResponseDTO,
    AdminSetUserActiveRequestDTO,
    AdminStatsResponseDTO,
    AdminUpdateUserRequestDTO,
    AdminUserSummaryDTO,
)
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.exceptions import AccountInActiveCompetitionError
from src.modules.user.application.use_cases.admin_delete_user_use_case import (
    AdminDeleteUserUseCase,
)
from src.modules.user.application.use_cases.admin_list_users_use_case import (
    AdminListUsersUseCase,
)
from src.modules.user.application.use_cases.admin_set_user_active_use_case import (
    AdminSetUserActiveUseCase,
)
from src.modules.user.application.use_cases.admin_update_user_use_case import (
    AdminUpdateUserUseCase,
)
from src.modules.user.application.use_cases.get_admin_stats_use_case import (
    GetAdminStatsUseCase,
)
from src.modules.user.domain.errors.user_errors import DuplicateEmailError
from src.modules.user.domain.exceptions import (
    AccountAnonymizedError,
)
from src.modules.user.infrastructure.api.authorization import require_admin
from src.modules.user.infrastructure.api.cuenta_retenida import (
    cuenta_anonimizada,
    cuenta_retenida,
)
from src.modules.user.infrastructure.api.v1.codigos_de_cuenta import (
    EMAIL_ALREADY_IN_USE,
    TEXTOS as TEXTOS_DE_CUENTA,
)
from src.shared.infrastructure.api.respuesta_con_codigo import respuesta_con_codigo
from src.shared.infrastructure.http.http_context_validator import (
    get_trusted_client_ip,
    get_user_agent,
)
from src.shared.infrastructure.http.paginacion import parametro_offset

router = APIRouter()


@router.get(
    "/stats",
    response_model=AdminStatsResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Estadisticas globales de la plataforma (Admin)",
)
async def get_admin_stats(
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: GetAdminStatsUseCase = Depends(get_get_admin_stats_use_case),
):
    require_admin(current_user)
    return await use_case.execute()


@router.get(
    "/users",
    response_model=AdminListUsersResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Listar usuarios (Admin)",
)
async def list_users(
    search: str | None = Query(default=None),
    is_admin_filter: bool | None = Query(default=None, alias="is_admin"),
    is_active: bool | None = Query(default=None),
    email_verified: bool | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = parametro_offset(),
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: AdminListUsersUseCase = Depends(get_admin_list_users_use_case),
):
    require_admin(current_user)
    request = AdminListUsersRequestDTO(
        search=search,
        is_admin=is_admin_filter,
        is_active=is_active,
        email_verified=email_verified,
        limit=limit,
        offset=offset,
    )
    return await use_case.execute(request)


@router.put(
    "/users/{user_id}",
    response_model=AdminUserSummaryDTO,
    status_code=status.HTTP_200_OK,
    summary="Editar un usuario (Admin)",
    description=(
        "Un correo nuevo queda pendiente hasta que el usuario lo confirme desde esa "
        "dirección (BE #753): la respuesta trae `pending_email`."
    ),
    responses={409: {"description": "`error_code` EMAIL_ALREADY_IN_USE: otra cuenta ya lo usa."}},
)
async def update_user(
    request: Request,
    user_id: str,
    body: AdminUpdateUserRequestDTO,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: AdminUpdateUserUseCase = Depends(get_admin_update_user_use_case),
):
    require_admin(current_user)
    try:
        # Quién y desde dónde, para el log de seguridad (F-20)
        return await use_case.execute(
            user_id,
            body,
            actor_user_id=str(current_user.id),
            ip_address=get_trusted_client_ip(
                request, settings.TRUSTED_PROXIES, settings.TRUST_CLOUDFLARE_HEADERS
            ),
            user_agent=get_user_agent(request),
        )
    except AccountAnonymizedError:
        # Una cuenta borrada no vuelve a tener datos (2 dic 2026)
        return cuenta_anonimizada()
    except DuplicateEmailError:
        # Con su código, para que la app lo diga en su idioma (y sin el correo en el texto)
        return respuesta_con_codigo(
            status.HTTP_409_CONFLICT, TEXTOS_DE_CUENTA, EMAIL_ALREADY_IN_USE
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.put(
    "/users/{user_id}/active",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Activar o desactivar una cuenta (Admin)",
)
async def set_user_active(
    request: Request,
    user_id: str,
    body: AdminSetUserActiveRequestDTO,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: AdminSetUserActiveUseCase = Depends(get_admin_set_user_active_use_case),
):
    require_admin(current_user)
    try:
        # Quién y desde dónde, para el log de seguridad (BE #744)
        await use_case.execute(
            user_id,
            body.is_active,
            actor_user_id=str(current_user.id),
            ip_address=get_trusted_client_ip(
                request, settings.TRUSTED_PROXIES, settings.TRUST_CLOUDFLARE_HEADERS
            ),
            user_agent=get_user_agent(request),
        )
    except AccountAnonymizedError:
        # Una cuenta borrada no vuelve (2 dic 2026)
        return cuenta_anonimizada()
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.delete(
    "/users/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Borrar una cuenta (Admin)",
    description=(
        "Borra la cuenta: la anonimiza como «Jugador eliminado», sin datos personales, y "
        "lo jugado con los demás se queda (ADR-059). 409 ACCOUNT_IN_ACTIVE_COMPETITION, "
        "con `blocking`, mientras esté en un torneo o una partida rápida sin terminar. "
        "404 si no existe o ya está borrada."
    ),
    responses={
        409: {
            "model": AccountInActiveCompetitionResponseDTO,
            "description": "`error_code` ACCOUNT_IN_ACTIVE_COMPETITION con `blocking`.",
        }
    },
)
async def delete_user(
    request: Request,
    user_id: str,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: AdminDeleteUserUseCase = Depends(get_admin_delete_user_use_case),
):
    require_admin(current_user)
    if user_id == str(current_user.id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Admins cannot delete their own account",
        )
    # Quién y desde dónde, para el log de seguridad (F-20)
    try:
        await use_case.execute(
            user_id,
            actor_user_id=str(current_user.id),
            ip_address=get_trusted_client_ip(
                request, settings.TRUSTED_PROXIES, settings.TRUST_CLOUDFLARE_HEADERS
            ),
            user_agent=get_user_agent(request),
        )
    except AccountInActiveCompetitionError as error:
        return cuenta_retenida(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
