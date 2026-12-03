"""
Profile & Feed Routes - API REST Layer (Infrastructure).

Perfiles de jugador y feed de actividad entre amigos (BE #176).
"""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from src.config.dependencies import (
    get_current_user,
    get_feed_unseen_count_use_case,
    get_friends_feed_use_case,
    get_games_together_use_case,
    get_mark_feed_as_seen_use_case,
    get_my_badge_use_case,
    get_player_activity_use_case,
    get_player_profile_use_case,
    get_report_player_use_case,
)
from src.config.rate_limit import PLAYER_REPORT_LIMIT, limiter
from src.modules.social.application.dto.badge_dto import BadgeResponseDTO, GetMyBadgeRequestDTO
from src.modules.social.application.dto.head_to_head_dto import GamesTogetherPageDTO
from src.modules.social.application.dto.player_report_dto import (
    ReportPlayerBodyDTO,
    ReportPlayerRequestDTO,
    ReportPlayerResponseDTO,
)
from src.modules.social.application.dto.profile_dto import (
    FeedResponseDTO,
    FeedUnseenCountResponseDTO,
    PlayerProfileResponseDTO,
)
from src.modules.social.application.exceptions import (
    ProfileNotVisibleError,
    ReportedPlayerNotFoundError,
    ReporterNotFoundError,
    ReportLimitReachedError,
)
from src.modules.social.application.use_cases.get_feed_unseen_count_use_case import (
    GetFeedUnseenCountUseCase,
)
from src.modules.social.application.use_cases.get_friends_feed_use_case import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    GetFriendsFeedUseCase,
)
from src.modules.social.application.use_cases.get_games_together_use_case import (
    GetGamesTogetherUseCase,
)
from src.modules.social.application.use_cases.get_my_badge_use_case import GetMyBadgeUseCase
from src.modules.social.application.use_cases.get_player_activity_use_case import (
    GetPlayerActivityUseCase,
)
from src.modules.social.application.use_cases.get_player_profile_use_case import (
    GetPlayerProfileUseCase,
)
from src.modules.social.application.use_cases.mark_feed_as_seen_use_case import (
    MarkFeedAsSeenUseCase,
)
from src.modules.social.application.use_cases.report_player_use_case import (
    ReportPlayerUseCase,
)
from src.modules.social.domain.entities.player_report import CannotReportYourselfError
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.shared.infrastructure.api.respuesta_con_codigo import respuesta_con_codigo

logger = logging.getLogger(__name__)
router = APIRouter()

# Un perfil que no se puede ver responde 404, nunca 403: un 403 diria "existe
# pero no puedes verlo", y probar identificadores serviria para averiguar que
# cuentas hay. Es la misma respuesta que para una cuenta inexistente.
PROFILE_NOT_FOUND = "Profile not found"


@router.get(
    "/users/{user_id}/profile",
    response_model=PlayerProfileResponseDTO,
    summary="Get a player's profile",
    description=(
        "Any registered user sees the minimum card — name, surname and photo — which is "
        "what makes it possible to recognise someone found by name before sending them a "
        "request, plus their handicap unless either of you has blocked the other. Stats, "
        "head-to-head and the first page of games played together come back as null "
        "unless you are friends. Returns 404 only when the player does not exist or has "
        "been deactivated."
    ),
)
async def get_player_profile(
    user_id: UUID,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: GetPlayerProfileUseCase = Depends(get_player_profile_use_case),
):
    try:
        return await use_case.execute(str(current_user.id), str(user_id))
    except ProfileNotVisibleError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PROFILE_NOT_FOUND) from e


@router.get(
    "/users/{user_id}/activity",
    response_model=FeedResponseDTO,
    summary="Get a player's published achievements",
    description=(
        "The achievements a friend has published, newest first. Friends only: 403 "
        "otherwise, since the player's existence is already public. 404 means the player "
        "does not exist. An empty list means they publish nothing, which is not an error."
    ),
)
async def get_player_activity(
    user_id: UUID,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: GetPlayerActivityUseCase = Depends(get_player_activity_use_case),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    cursor: str | None = Query(None, description="From a previous response's next_cursor"),
):
    try:
        return await use_case.execute(
            str(current_user.id), str(user_id), limit=limit, cursor=cursor
        )
    except ProfileNotVisibleError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PROFILE_NOT_FOUND) from e


@router.get(
    "/users/{user_id}/games-together",
    response_model=GamesTogetherPageDTO,
    summary="Get the games you finished with a friend",
    description=(
        "Finished quick matches and tournament games you both played, on the same side "
        "or on opposite sides, newest first, 5 per page with a cursor. Quick matches "
        "either of you hid are left out. Friends only: 403 otherwise. 404 means the "
        "player does not exist. Your own profile has no games together: an empty page."
    ),
)
async def get_games_together(
    user_id: UUID,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: GetGamesTogetherUseCase = Depends(get_games_together_use_case),
    cursor: str | None = Query(None, description="From a previous response's next_cursor"),
):
    try:
        return await use_case.execute(str(current_user.id), str(user_id), cursor=cursor)
    except ProfileNotVisibleError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PROFILE_NOT_FOUND) from e


@router.get(
    "/users/me/feed",
    response_model=FeedResponseDTO,
    summary="Get my activity feed",
    description=(
        "What you and your friends have achieved, newest first by publication time, "
        "paginated by cursor rather than page number — the feed grows from the top, so "
        "an offset would repeat entries. `unseen_count` counts what was published since "
        "your last visit, your own entries included, capped at 99."
    ),
)
async def get_my_feed(
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: GetFriendsFeedUseCase = Depends(get_friends_feed_use_case),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    cursor: str | None = Query(None, description="From a previous response's next_cursor"),
):
    return await use_case.execute(str(current_user.id), limit=limit, cursor=cursor)


@router.get(
    "/users/me/feed/unseen-count",
    response_model=FeedUnseenCountResponseDTO,
    summary="Count what is new in my feed",
    description=(
        "The number on the Activity button, without loading the feed: entries published "
        "since your last visit, your own included, capped at 99. "
        "Everything counts if you have never opened the feed. Same number as the "
        "feed's `unseen_count`."
    ),
)
@limiter.limit("120/minute")  # Por usuario (#273): se pide al abrir la app y al volver
async def get_my_feed_unseen_count(
    request: Request,  # noqa: ARG001 - Requerido por SlowAPI limiter
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: GetFeedUnseenCountUseCase = Depends(get_feed_unseen_count_use_case),
) -> FeedUnseenCountResponseDTO:
    return await use_case.execute(str(current_user.id))


@router.get(
    "/users/me/badge",
    response_model=BadgeResponseDTO,
    summary="The number on the app icon",
    description=(
        "What is new in Activity (the feed's rule, without what is counted below) plus "
        "one per thing waiting for you, like the dashboard's pending actions: tournament "
        "invitations to answer, matches open for scoring today or with your rival's holes "
        "to validate (once per match), quick matches in progress, enrollment requests to "
        "approve, envelopes, sessions without matches, places from a waiting list, "
        "handicaps not updated with the RFEG, pending friend requests (one in all) and a "
        "missing handicap. Capped at 99."
    ),
)
@limiter.limit("60/minute")  # Por usuario: cuesta más que el de Actividad (revisión)
async def get_my_badge(
    request: Request,  # noqa: ARG001 - Requerido por SlowAPI limiter
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: GetMyBadgeUseCase = Depends(get_my_badge_use_case),
) -> BadgeResponseDTO:
    return await use_case.execute(GetMyBadgeRequestDTO(user_id=str(current_user.id)))


@router.put(
    "/users/me/feed/seen",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Mark the feed as seen",
    description=(
        "Clears the unseen counter. Separate from reading the feed on purpose: clients "
        "also fetch the feed to refresh in the background, and that should not clear it."
    ),
)
async def mark_feed_as_seen(
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: MarkFeedAsSeenUseCase = Depends(get_mark_feed_as_seen_use_case),
):
    await use_case.execute(str(current_user.id))


# ============================================================================
# DENUNCIAR A UN JUGADOR (1 dic 2026, ADR-059)
# ============================================================================

_TEXTOS_DE_LA_DENUNCIA = {
    CannotReportYourselfError.error_code: "You cannot report yourself.",
    ReportedPlayerNotFoundError.error_code: "User not found.",
    ReportLimitReachedError.error_code: (
        "You have sent too many reports today. Please try again tomorrow."
    ),
}


@router.post(
    "/users/{user_id}/report",
    response_model=ReportPlayerResponseDTO,
    status_code=status.HTTP_201_CREATED,
    summary="Report a player",
    description=(
        "Reports another player to the app's mailbox (plain text). The reported player "
        "is not told anything. 400 CANNOT_REPORT_YOURSELF; 404 USER_NOT_FOUND (missing, "
        "deactivated, or has blocked the reporter); 422 invalid "
        "reason or details over 500 characters; 429 REPORT_LIMIT_REACHED after 10 reports "
        "in 24 hours. Reporting the same player again within 24 hours is stored without "
        "a second notice. Rate limited to 20 per hour per user."
    ),
)
@limiter.limit(PLAYER_REPORT_LIMIT)
async def report_player(
    request: Request,  # noqa: ARG001 - Required by SlowAPI for rate limiting
    user_id: UUID,
    datos: ReportPlayerBodyDTO,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: ReportPlayerUseCase = Depends(get_report_player_use_case),
):
    """Guarda la denuncia y avisa al buzón de la app."""
    try:
        return await use_case.execute(
            ReportPlayerRequestDTO(
                reporter_id=str(current_user.id),
                reported_id=str(user_id),
                reason=datos.reason,
                details=datos.details,
            )
        )
    except CannotReportYourselfError:
        estado, codigo = status.HTTP_400_BAD_REQUEST, CannotReportYourselfError.error_code
    except ReportedPlayerNotFoundError:
        estado, codigo = status.HTTP_404_NOT_FOUND, ReportedPlayerNotFoundError.error_code
    except ReportLimitReachedError:
        estado, codigo = status.HTTP_429_TOO_MANY_REQUESTS, ReportLimitReachedError.error_code
    except ReporterNotFoundError:
        # Su cuenta se borró a mitad de la petición: lo mismo que una sesión sin cuenta
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuario no encontrado"
        ) from None
    return respuesta_con_codigo(estado, _TEXTOS_DE_LA_DENUNCIA, codigo)
