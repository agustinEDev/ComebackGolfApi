"""
Rutas de los enlaces de invitación por WhatsApp (ADR-066, ADR-067).

- `POST /invite-links`: el creador obtiene (o crea) el enlace de grupo de su torneo, o el
  personal de un hueco de su partida rápida (`personal_for`).
- `POST /invite-links/{link_id}/rotate` y `/revoke`: sacar otro, anularlo.
- `POST /invite-links/{link_id}/approval`: el organizador aprueba (o no) cada entrada.
- `GET /invite-links/{token}`: la vista previa, sin sesión.
- `POST /invite-links/{token}/join`: entrar, con sesión y CSRF; sin correo verificado. Con
  uno personal, en su hueco y con la barra que elija.
- `GET /invite-links/{token}/card`: la tarjeta HTML de WhatsApp, sin sesión.

Los errores llevan su `error_code` en la raíz y un texto fijo: 404 `INVITE_LINK_NOT_FOUND`
(el mismo para un token malo, uno de un enlace que no existe y uno ajeno) y 409
`INVITE_LINK_NOT_AVAILABLE` con `reason` (CLOSED, FULL, REVOKED, OWN_LINK, y con uno
personal ALREADY_USED o ALREADY_PLAYING). Una partida rápida no tiene enlace de grupo: 422
`GROUP_LINK_NOT_FOR_QUICK_MATCH`. Una barra que el campo no tiene: 422 `INVALID_TEE`; una
barra con un enlace de grupo: 422 `TEE_ONLY_WITH_PERSONAL_LINK`. Crear
y sacar otro comparten 100 enlaces nuevos al día por usuario: 429
`INVITE_LINK_LIMIT_REACHED`.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request, Response, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, model_validator

from src.config.dependencies import (
    get_current_user,
    get_current_user_optional,
    get_get_my_invite_link_use_case,
    get_join_by_invite_link_use_case,
    get_preview_invite_link_use_case,
    get_revoke_invite_link_use_case,
    get_rotate_invite_link_use_case,
    get_set_invite_link_approval_use_case,
    get_sitio_de_los_enlaces,
)
from src.config.rate_limit import limite_de_lo_publico, limiter
from src.modules.competition.application.services.genero_obligatorio import (
    SIN_GENERO_PARA_APUNTARSE,
)
from src.modules.competition.application.services.handicap_obligatorio import (
    SIN_HANDICAP_PARA_APUNTARSE,
)
from src.modules.golf_course.application.dtos.patron_de_barra import (
    TEE_COLOR_PATTERN,
    TEE_GENDER_PATTERN,
    require_tee_pair,
)
from src.modules.invite_link.application.dto.invite_link_dto import (
    EstadoDeLaVista,
    GetMyInviteLinkRequestDTO,
    InviteLinkActionRequestDTO,
    InviteLinkApprovalResponseDTO,
    InviteLinkPreviewDTO,
    InviteLinkResponseDTO,
    JoinByInviteLinkRequestDTO,
    JoinByInviteLinkResponseDTO,
    PreviewInviteLinkRequestDTO,
    SetInviteLinkApprovalRequestDTO,
)
from src.modules.invite_link.application.exceptions import (
    BarraSoloConElPersonalError,
    GroupLinkNotSupportedError,
    InviteLinkApprovalNotSupportedError,
    InviteLinkLimitReachedError,
    InviteLinkNotAvailableError,
    InviteLinkNotFoundError,
)
from src.modules.invite_link.application.ports.destinos_port import (
    BarraFijaError,
    BarraNoValidaError,
    PerfilIncompletoParaEntrarError,
)
from src.modules.invite_link.application.use_cases.get_my_invite_link_use_case import (
    GetMyInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.join_by_invite_link_use_case import (
    JoinByInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.preview_invite_link_use_case import (
    PreviewInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.revoke_invite_link_use_case import (
    RevokeInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.rotate_invite_link_use_case import (
    RotateInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.set_invite_link_approval_use_case import (
    SetInviteLinkApprovalUseCase,
)
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.invite_link.infrastructure.api.v1.tarjeta_de_whatsapp import tarjeta
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.shared.infrastructure.api.respuesta_con_codigo import respuesta_con_codigo

router = APIRouter(prefix="/invite-links", tags=["Invite Links"])

NOT_FOUND = "INVITE_LINK_NOT_FOUND"
TEXTOS = {
    NOT_FOUND: "Este enlace de invitación no existe.",
    InviteLinkNotAvailableError.error_code: "Ya no se puede entrar con este enlace.",
    InviteLinkApprovalNotSupportedError.error_code: (
        "Aprobar cada entrada solo se puede en el enlace de un torneo privado."
    ),
    InviteLinkLimitReachedError.error_code: (
        "Has creado muchos enlaces hoy. Usa el que tienes o vuelve a probar mañana."
    ),
    GroupLinkNotSupportedError.error_code: (
        "Una partida rápida no tiene enlace de grupo: invita a cada uno con su enlace."
    ),
    BarraNoValidaError.error_code: "Esa barra no es de este campo.",
    BarraFijaError.error_code: (
        "La partida ya ha empezado: juegas con la barra que te puso quien te invitó."
    ),
    BarraSoloConElPersonalError.error_code: (
        "La barra se elige al entrar solo con una invitación personal."
    ),
    # Los mismos textos que al apuntarse o aceptar una invitación
    "GENDER_REQUIRED": SIN_GENERO_PARA_APUNTARSE,
    "HANDICAP_REQUIRED": SIN_HANDICAP_PARA_APUNTARSE,
}

# Un token es corto (45 caracteres). Su largo no va en la validación de la ruta (su 422
# devolvería lo enviado en `input`): uno de más de 64 se mira a mano, antes de su firma, y
# es el 404 de un token malo (la tarjeta, la genérica)
Token = Annotated[str, Path(min_length=1)]
LARGO_MAXIMO_DEL_TOKEN = 64


def _demasiado_largo(token: str) -> bool:
    return len(token) > LARGO_MAXIMO_DEL_TOKEN


# Los límites cuentan por usuario (o red) en toda la ruta, no por cada enlace o token: la
# clave de SlowAPI lleva la dirección, y con ella el id o el token, así que encadenando ids
# o tokens cada uno tendría su contador (pasada en el Kind, 11 dic 2026). La tarjeta, no:
# la piden los rastreadores, que en producción comparten el contador de red (ADR-038), y
# un token malo no toca la base
_SACAR_OTRO = "invite-link-rotate"
_APROBACION = "invite-link-approval"
_VISTA_PREVIA = "invite-link-preview"
_ENTRAR = "invite-link-join"


class GetMyInviteLinkBody(BaseModel):
    """
    El destino del enlace: un torneo (el de grupo) o una partida rápida, que solo tiene el
    personal de cada hueco (`personal_for`, ADR-067).
    """

    target_kind: InviteTargetKind
    target_id: UUID
    personal_for: UUID | None = Field(
        None,
        description="El hueco (participant_id) de la partida rápida para el que se pide su "
        "enlace personal; sin él en una partida rápida, 422 GROUP_LINK_NOT_FOR_QUICK_MATCH.",
    )


class JoinByInviteLinkBody(BaseModel):
    """
    La barra con la que juega quien entra con un enlace personal (ADR-067): opcional; sin
    ella (o la misma), la del hueco. Color y género van juntos.
    """

    tee_color: str | None = Field(None, pattern=TEE_COLOR_PATTERN)
    tee_gender: str | None = Field(None, pattern=TEE_GENDER_PATTERN)

    @model_validator(mode="after")
    def _juntos(self) -> "JoinByInviteLinkBody":
        require_tee_pair(self.tee_color, self.tee_gender)
        return self


def _no_existe():
    return respuesta_con_codigo(status.HTTP_404_NOT_FOUND, TEXTOS, NOT_FOUND)


def _sin_presupuesto():
    return respuesta_con_codigo(
        status.HTTP_429_TOO_MANY_REQUESTS, TEXTOS, InviteLinkLimitReachedError.error_code
    )


def _sin_grupo():
    return respuesta_con_codigo(
        status.HTTP_422_UNPROCESSABLE_CONTENT, TEXTOS, GroupLinkNotSupportedError.error_code
    )


@router.post(
    "",
    response_model=InviteLinkResponseDTO,
    summary="Mi enlace de invitación",
    description=(
        "El creador obtiene el enlace de grupo de su torneo, o con `personal_for` el personal "
        "de un hueco libre de su partida rápida; si no tiene, se crea. El personal vivo se "
        "devuelve aunque ya esté usado (`used_at`): para cambiarlo, sacar otro. Una partida "
        "rápida sin `personal_for`: 422 GROUP_LINK_NOT_FOR_QUICK_MATCH."
    ),
)
async def get_my_invite_link(
    body: GetMyInviteLinkBody,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: GetMyInviteLinkUseCase = Depends(get_get_my_invite_link_use_case),
):
    try:
        return await use_case.execute(
            GetMyInviteLinkRequestDTO(
                user_id=current_user.id,
                target_kind=body.target_kind,
                target_id=body.target_id,
                personal_for=body.personal_for,
            )
        )
    except InviteLinkNotFoundError:
        return _no_existe()
    except InviteLinkLimitReachedError:
        return _sin_presupuesto()
    except GroupLinkNotSupportedError:
        return _sin_grupo()


@router.post(
    "/{link_id}/rotate",
    response_model=InviteLinkResponseDTO,
    summary="Sacar otro enlace",
    description=(
        "El de antes deja de valer. Solo su creador. Del personal de un hueco, otro personal "
        "del mismo hueco. De uno de grupo de una partida rápida (de antes), 422 "
        "GROUP_LINK_NOT_FOR_QUICK_MATCH."
    ),
)
# Cada vez crea una fila (las anuladas se quedan: las inscripciones y los participantes
# dicen por qué enlace entró cada uno): un límite propio por usuario, y además el
# presupuesto de enlaces nuevos del día, compartido con crear (429 INVITE_LINK_LIMIT_REACHED)
@limiter.shared_limit("10/minute;100/day", scope=_SACAR_OTRO)
async def rotate_invite_link(
    request: Request,  # noqa: ARG001 - Requerido por SlowAPI limiter
    link_id: UUID,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: RotateInviteLinkUseCase = Depends(get_rotate_invite_link_use_case),
):
    try:
        return await use_case.execute(
            InviteLinkActionRequestDTO(user_id=current_user.id, link_id=link_id)
        )
    except InviteLinkNotFoundError:
        return _no_existe()
    except InviteLinkLimitReachedError:
        return _sin_presupuesto()
    except GroupLinkNotSupportedError:
        return _sin_grupo()


@router.post(
    "/{link_id}/revoke",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Anular el enlace",
    description="Deja de valer. Solo su creador.",
)
async def revoke_invite_link(
    link_id: UUID,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: RevokeInviteLinkUseCase = Depends(get_revoke_invite_link_use_case),
):
    try:
        await use_case.execute(InviteLinkActionRequestDTO(user_id=current_user.id, link_id=link_id))
    except InviteLinkNotFoundError:
        return _no_existe()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class SetApprovalBody(BaseModel):
    """Si el organizador aprueba cada entrada que llegue por el enlace."""

    requires_approval: bool


@router.post(
    "/{link_id}/approval",
    response_model=InviteLinkApprovalResponseDTO,
    summary="Aprobar cada entrada",
    description=(
        "Solo el creador, mientras el torneo sea suyo. Encenderlo, en el enlace vivo de su "
        "torneo privado: quien entre con él deja su solicitud, que aprueba o rechaza como "
        "las demás. Sacar otro enlace lo conserva. Al pasar de encendido a apagado, con el "
        "torneo abierto, aprueba las pedidas por ese enlace (no las de otros), por "
        "orden de llegada mientras quepan; las demás siguen pendientes. Apagarlo vale "
        "también en uno anulado y en una partida rápida (no cambia nada). Si el torneo pasa "
        "a público, deja de aplicarse. Al encenderlo: 422 INVITE_LINK_APPROVAL_NOT_SUPPORTED "
        "con `reason` QUICK_MATCH o PUBLIC_TOURNAMENT; 409 INVITE_LINK_NOT_AVAILABLE "
        "(REVOKED) si está anulado. `approved_count`: cuántas entraron al apagarlo."
    ),
)
# Apagarla aprueba solicitudes en bloque: un límite por usuario de las mismas cifras que
# sacar otro (10/minuto y 100/día), con su propio contador
@limiter.shared_limit("10/minute;100/day", scope=_APROBACION)
async def set_invite_link_approval(
    request: Request,  # noqa: ARG001 - Requerido por SlowAPI limiter
    link_id: UUID,
    body: SetApprovalBody,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: SetInviteLinkApprovalUseCase = Depends(get_set_invite_link_approval_use_case),
):
    try:
        return await use_case.execute(
            SetInviteLinkApprovalRequestDTO(
                user_id=current_user.id,
                link_id=link_id,
                requires_approval=body.requires_approval,
            )
        )
    except InviteLinkNotFoundError:
        return _no_existe()
    except InviteLinkNotAvailableError as e:
        return respuesta_con_codigo(
            status.HTTP_409_CONFLICT, TEXTOS, e.error_code, reason=e.reason.value
        )
    except InviteLinkApprovalNotSupportedError as e:
        return respuesta_con_codigo(
            status.HTTP_422_UNPROCESSABLE_CONTENT, TEXTOS, e.error_code, reason=e.reason
        )


@router.get(
    "/{token}",
    response_model=InviteLinkPreviewDTO,
    summary="Vista previa de un enlace",
    description=(
        "Sin sesión: quién invita (su alias si lo tiene) y lo justo del torneo o la partida. "
        "Con sesión (opcional), `requires_approval` es false si quien mira ya está invitado "
        "por el organizador: entraría directo."
    ),
)
@limiter.shared_limit(limite_de_lo_publico, scope=_VISTA_PREVIA)
async def preview_invite_link(
    request: Request,  # noqa: ARG001 - Requerido por SlowAPI limiter
    token: Token,
    current_user: UserResponseDTO | None = Depends(get_current_user_optional),
    use_case: PreviewInviteLinkUseCase = Depends(get_preview_invite_link_use_case),
):
    if _demasiado_largo(token):
        return _no_existe()
    try:
        return await use_case.execute(
            PreviewInviteLinkRequestDTO(
                token=token, viewer_id=current_user.id if current_user is not None else None
            )
        )
    except InviteLinkNotFoundError:
        return _no_existe()


async def _responde(use_case: JoinByInviteLinkUseCase, request: JoinByInviteLinkRequestDTO):
    """Entrar: los errores con su código."""
    if _demasiado_largo(request.token):
        return _no_existe()
    try:
        return await use_case.execute(request)
    except InviteLinkNotFoundError:
        return _no_existe()
    except InviteLinkNotAvailableError as e:
        return respuesta_con_codigo(
            status.HTTP_409_CONFLICT, TEXTOS, e.error_code, reason=e.reason.value
        )
    except PerfilIncompletoParaEntrarError as e:
        return respuesta_con_codigo(status.HTTP_400_BAD_REQUEST, TEXTOS, e.error_code)
    except (BarraNoValidaError, BarraSoloConElPersonalError, BarraFijaError) as e:
        # La barra fija es del estado de la partida (409); las otras, del cuerpo (422)
        estado = (
            status.HTTP_409_CONFLICT
            if isinstance(e, BarraFijaError)
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        return respuesta_con_codigo(estado, TEXTOS, e.error_code)


@router.post(
    "/{token}/join",
    response_model=JoinByInviteLinkResponseDTO,
    summary="Entrar con un enlace",
    description=(
        "Con sesión y CSRF; sin correo verificado. Ya dentro: 200 con `already_in`. Con un "
        "enlace personal, ocupa su hueco con lo anotado y lo gasta (un solo uso); el cuerpo "
        "puede traer otra barra (`tee_color` y `tee_gender`), solo con la partida sin "
        "empezar (si no, 409 TEE_LOCKED), y sin él juega con la del hueco. 409 INVITE_LINK_NOT_AVAILABLE con `reason` (ALREADY_USED si ya lo usó "
        "otro; CLOSED si su hueco ya no está libre); 400 GENDER_REQUIRED o HANDICAP_REQUIRED; "
        "422 INVALID_TEE, o TEE_ONLY_WITH_PERSONAL_LINK con un enlace de grupo."
    ),
)
@limiter.shared_limit(limite_de_lo_publico, scope=_ENTRAR)
async def join_by_invite_link(
    request: Request,  # noqa: ARG001 - Requerido por SlowAPI limiter
    token: Token,
    body: JoinByInviteLinkBody | None = None,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: JoinByInviteLinkUseCase = Depends(get_join_by_invite_link_use_case),
):
    barra = body or JoinByInviteLinkBody()
    return await _responde(
        use_case,
        JoinByInviteLinkRequestDTO(
            token=token,
            user_id=current_user.id,
            tee_color=barra.tee_color,
            tee_gender=barra.tee_gender,
        ),
    )


@router.get(
    "/{token}/card",
    response_class=HTMLResponse,
    summary="Tarjeta de WhatsApp",
    description="HTML mínimo con Open Graph para los rastreadores, sin script. Siempre 200.",
)
@limiter.limit(limite_de_lo_publico)
async def invite_link_card(
    request: Request,  # noqa: ARG001 - Requerido por SlowAPI limiter
    token: Token,
    use_case: PreviewInviteLinkUseCase = Depends(get_preview_invite_link_use_case),
    sitio: str = Depends(get_sitio_de_los_enlaces),
):
    base = sitio.rstrip("/")
    try:
        vista = (
            None
            if _demasiado_largo(token)
            else await use_case.execute(PreviewInviteLinkRequestDTO(token=token))
        )
    except InviteLinkNotFoundError:
        vista = None
    # Uno anulado o ya gastado da la genérica (M1, ADR-067), como uno que no existe: no
    # dice nada de él
    if vista is None or vista.state in (EstadoDeLaVista.REVOKED, EstadoDeLaVista.USED):
        vista, url = None, f"{base}/"
    else:
        # La dirección con el token canónico, el que devuelve la vista previa
        url = f"{base}/i/{vista.token}"
    return HTMLResponse(
        tarjeta(vista, url, sitio),
        headers={
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex",
            "Referrer-Policy": "no-referrer",
        },
    )
