"""
Rutas de compartir por WhatsApp (ADR-068).

- `POST /shares`: compartir una clasificación, una tarjeta o las estadísticas propias
  (sesión y CSRF; sin correo verificado). Se lee con las reglas del dueño, como quien
  comparte: lo que no ve, el mismo 404 que lo que no existe (`SHARE_TARGET_NOT_FOUND`). Sin
  empezar, sin terminar o sin golpes: 409 `SHARE_NOT_AVAILABLE` con `reason`. Tipo y alcance
  que no van juntos: 422 `SHARE_NOT_SUPPORTED`; un cuerpo que no vale (un tema, un tipo o
  un campo que no existen), el mismo 422, sin repetir lo enviado (`RutaDeCompartir`).
  20 por minuto y 200 al día por cuenta: 429 `SHARE_LIMIT_REACHED`.
- `GET /shares/{ref}`: la ficha mínima de la página /c/, sin sesión (con ella, además la
  pantalla del destino). Una referencia mala o que no existe: 404 `SHARE_NOT_FOUND`.
- `GET /shares/{ref}/card`: la tarjeta HTML de WhatsApp para los robots. Siempre 200.
- `GET|HEAD /shares/{ref}/image/v{n}/{light|dark}.png`: la imagen, inmutable (un día en
  Cloudflare, para que un borrado dure como mucho eso). Con query string, 404: cada una
  sería otra entrada en la caché de Cloudflare y haría pintar otra vez. HEAD no pinta.

La referencia va en la ruta y deja ver lo compartido: no sale en los logs ni en Sentry
(`rutas_con_token_tapado`).
"""

import logging
from collections.abc import Callable, Coroutine, Sequence
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from src.config.dependencies import (
    get_create_share_use_case,
    get_current_user,
    get_current_user_optional,
    get_public_share_use_case,
    get_share_image_use_case,
    get_sitio_de_los_compartidos,
)
from src.config.rate_limit import limite_de_lo_publico, limiter
from src.modules.share.application.dto.share_dto import (
    CreateShareRequestDTO,
    CreateShareResponseDTO,
    PublicShareRequestDTO,
    PublicShareResponseDTO,
    ShareImageRequestDTO,
)
from src.modules.share.application.exceptions import (
    PintorOcupadoError,
    ShareLimitReachedError,
    ShareNotAvailableError,
    ShareNotFoundError,
    ShareNotSupportedError,
    ShareTargetNotFoundError,
    ShareTooBigError,
)
from src.modules.share.application.services.rutas_del_compartido import (
    VERSION_DE_LA_IMAGEN,
    url_de_la_pagina,
)
from src.modules.share.application.use_cases.create_share_use_case import CreateShareUseCase
from src.modules.share.application.use_cases.get_public_share_use_case import (
    GetPublicShareUseCase,
)
from src.modules.share.application.use_cases.get_share_image_use_case import (
    GetShareImageUseCase,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.share.infrastructure.api.v1.tarjeta_del_compartido import (
    imagen_absoluta,
    tarjeta,
)
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.shared.infrastructure.api.respuesta_con_codigo import respuesta_con_codigo
from src.shared.infrastructure.http.dominio_de_las_cookies import dominios_permitidos

TEXTOS = {
    ShareTargetNotFoundError.error_code: "No hemos encontrado lo que quieres compartir.",
    ShareNotAvailableError.error_code: "Todavía no hay nada que compartir.",
    ShareLimitReachedError.error_code: "Has compartido mucho hoy. Vuelve a probar mañana.",
    ShareTooBigError.error_code: "No hemos podido preparar lo que quieres compartir.",
    ShareNotSupportedError.error_code: "Eso no se puede compartir así.",
    ShareNotFoundError.error_code: "Este enlace no existe.",
    PintorOcupadoError.error_code: "No hemos podido preparar la imagen. Prueba otra vez.",
}


logger = logging.getLogger(__name__)


class ErrorDeCompartir(BaseModel):
    """El error de las rutas de compartir: un texto fijo y su código."""

    detail: str
    error_code: str


def _que_fallo(errores: Sequence[Any]) -> str:
    """
    «body.theme:enum, body.[extra]:extra_forbidden»: el campo y el tipo de cada fallo, nunca
    lo enviado (`input`). El nombre de un campo de más también lo escribe quien llama: no sale.
    """
    partes = []
    for error in errores:
        tipo = str(error.get("type", "?"))[:40]
        loc = [str(p)[:40] for p in error.get("loc", ())]
        if tipo == "extra_forbidden" and loc:
            loc[-1] = "[extra]"
        partes.append(f"{'.'.join(loc)}:{tipo}")
    return ", ".join(partes[:10])


class RutaDeCompartir(APIRoute):
    """
    Un cuerpo que no vale: 422 `SHARE_NOT_SUPPORTED` con su texto fijo, sin el `input` del 422
    de FastAPI, que repetiría lo enviado (caso A24); al log, qué campos fallaron. Solo estas
    rutas: el resto de la API sigue con el 422 de siempre.

    Va en todo el router, pero solo `POST /shares` puede dar 422: las GET reciben texto sin
    reglas (la referencia, la versión y el tema los mira la ruta o el caso de uso, con su 404).
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        manejador = super().get_route_handler()

        async def sin_eco(request: Request) -> Response:
            try:
                return await manejador(request)
            except RequestValidationError as error:
                logger.info("Compartir: cuerpo que no vale (%s)", _que_fallo(error.errors()))
                return respuesta_con_codigo(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    TEXTOS,
                    ShareNotSupportedError.error_code,
                )

        return sin_eco


router = APIRouter(prefix="/shares", tags=["Shares"], route_class=RutaDeCompartir)

# Su forma la mira el caso de uso (32 caracteres base64url) antes de tocar la base: nada de
# validación aquí, cuyo 422 devolvería lo enviado en `input`
Referencia = Annotated[str, Path(min_length=1)]

# Por usuario (o red) en toda la ruta, no por cada referencia (ver los enlaces, ADR-066). El
# tope de 200 al día lo cuenta la base (COMPARTIDOS_AL_DIA): aquí, solo el del minuto
_CREAR, _LEER, _TARJETA, _IMAGEN = "share-create", "share-read", "share-card", "share-image"

# Inmutable en el navegador y en WhatsApp; un día en Cloudflare (ADR-068)
CACHE_DE_LA_IMAGEN = "public, max-age=31536000, s-maxage=86400, immutable"
_SIN_CACHE = {"Cache-Control": "no-store"}


class CreateShareBody(BaseModel):
    """Qué se comparte, con qué tema, y el idioma y la zona de la web (opcionales)."""

    model_config = ConfigDict(extra="forbid")

    kind: ShareKind
    scope: ShareScope
    target_id: UUID | None = Field(
        None,
        description=(
            "OVERALL: el torneo. ROUND: la franja. RYDER_MATCH: el partido. STROKE_GROUP: la "
            "partida de stroke play. QUICK_MATCH: la partida rápida. Unas estadísticas, sin él."
        ),
    )
    subject_id: UUID | None = Field(
        None,
        description=(
            "Solo una tarjeta: de quién es (su cuenta; en una partida rápida, su participant_id)."
        ),
    )
    theme: Theme
    language: str | None = Field(None, max_length=35, description="El de la web («es», «en-GB»).")
    time_zone: str | None = Field(None, max_length=64, description="La del navegador (IANA).")


def _no_existe() -> Response:
    return respuesta_con_codigo(status.HTTP_404_NOT_FOUND, TEXTOS, ShareNotFoundError.error_code)


@router.post(
    "",
    response_model=CreateShareResponseDTO,
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ErrorDeCompartir,
            "description": (
                "SHARE_NOT_SUPPORTED: tipo y alcance que no van juntos, o un cuerpo que no vale "
                "(sin repetir lo enviado). SHARE_TOO_BIG: demasiado grande para compartirlo."
            ),
        }
    },
    summary="Compartir una clasificación, una tarjeta o las estadísticas",
    description=(
        "STANDINGS: la general de un torneo, la de una franja, un enfrentamiento de la Ryder "
        "o una partida rápida terminada. SCORECARD: la tarjeta de un jugador (Ryder, partida "
        "de stroke play, partida rápida). STATS: las estadísticas de quien comparte. Como lo "
        "ve quien comparte. Devuelve la página pública (no caduca), las rutas de sus dos "
        "imágenes y el mensaje para el ordenador."
    ),
)
@limiter.shared_limit("20/minute", scope=_CREAR)
async def create_share(
    request: Request,  # noqa: ARG001 - Requerido por SlowAPI limiter
    body: CreateShareBody,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: CreateShareUseCase = Depends(get_create_share_use_case),
):
    try:
        return await use_case.execute(
            CreateShareRequestDTO(
                user_id=current_user.id,
                is_admin=current_user.is_admin,
                # Como se le ve en la app: su alias si lo tiene, nunca su nombre legal
                sharer_name=current_user.display_name,
                kind=body.kind,
                scope=body.scope,
                target_id=body.target_id,
                subject_id=body.subject_id,
                theme=body.theme,
                language=body.language,
                account_language=current_user.language,
                time_zone=body.time_zone,
                account_time_zone=current_user.time_zone,
            )
        )
    except ShareTargetNotFoundError as e:
        return respuesta_con_codigo(status.HTTP_404_NOT_FOUND, TEXTOS, e.error_code)
    except ShareNotAvailableError as e:
        return respuesta_con_codigo(
            status.HTTP_409_CONFLICT, TEXTOS, e.error_code, reason=e.reason.value
        )
    except ShareLimitReachedError as e:
        return respuesta_con_codigo(status.HTTP_429_TOO_MANY_REQUESTS, TEXTOS, e.error_code)
    except (ShareTooBigError, ShareNotSupportedError) as e:
        return respuesta_con_codigo(status.HTTP_422_UNPROCESSABLE_CONTENT, TEXTOS, e.error_code)


@router.get(
    "/{ref}",
    response_model=PublicShareResponseDTO,
    summary="Ficha pública de un compartido",
    description=(
        "Sin sesión: lo que ya dice la imagen y su ruta. Con sesión, además `open_path`. Si lo "
        "compartido ya no existe, solo `state: GONE`."
    ),
)
@limiter.shared_limit(limite_de_lo_publico, scope=_LEER)
async def get_public_share(
    request: Request,  # noqa: ARG001 - Requerido por SlowAPI limiter
    ref: Referencia,
    current_user: UserResponseDTO | None = Depends(get_current_user_optional),
    use_case: GetPublicShareUseCase = Depends(get_public_share_use_case),
):
    try:
        return await use_case.execute(
            PublicShareRequestDTO(
                referencia=ref, viewer_id=current_user.id if current_user is not None else None
            )
        )
    except ShareNotFoundError:
        return _no_existe()


@router.get(
    "/{ref}/card",
    response_class=HTMLResponse,
    summary="Tarjeta de WhatsApp",
    description="HTML mínimo con Open Graph para los robots, sin script. Siempre 200.",
)
@limiter.shared_limit(limite_de_lo_publico, scope=_TARJETA)
async def share_card(
    request: Request,
    ref: Referencia,
    use_case: GetPublicShareUseCase = Depends(get_public_share_use_case),
    sitio: str = Depends(get_sitio_de_los_compartidos),
):
    try:
        ficha = await use_case.execute(PublicShareRequestDTO(referencia=ref))
    except ShareNotFoundError:
        ficha = None
    imagen = None
    if ficha is not None and ficha.image_path is not None:
        imagen = imagen_absoluta(
            str(request.base_url),
            request.headers.get("host"),
            ficha.image_path,
            dominios_permitidos(),
        )
    return HTMLResponse(
        tarjeta(ficha, url_de_la_pagina(sitio, ref), imagen, sitio),
        headers={
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex",
            "Referrer-Policy": "no-referrer",
        },
    )


@router.api_route(
    "/{ref}/image/v{version}/{theme}.png",
    methods=["GET", "HEAD"],
    response_class=Response,
    summary="Imagen de un compartido",
    description="PNG de 1200 x 630, inmutable. Tema `light` o `dark`. Sin query string.",
)
@limiter.shared_limit(limite_de_lo_publico, scope=_IMAGEN)
async def share_image(
    request: Request,
    ref: Referencia,
    version: str,
    theme: str,
    use_case: GetShareImageUseCase = Depends(get_share_image_use_case),
):
    tema = next((t for t in Theme if t.value == theme), None)
    if request.url.query or tema is None or version != str(VERSION_DE_LA_IMAGEN):
        return Response(status_code=status.HTTP_404_NOT_FOUND, headers=_SIN_CACHE)
    cabeza = request.method == "HEAD"
    try:
        respuesta = await use_case.execute(
            ShareImageRequestDTO(referencia=ref, theme=tema, pintar=not cabeza)
        )
    except ShareNotFoundError:
        return Response(status_code=status.HTTP_404_NOT_FOUND, headers=_SIN_CACHE)
    except PintorOcupadoError as e:
        ocupado = respuesta_con_codigo(status.HTTP_503_SERVICE_UNAVAILABLE, TEXTOS, e.error_code)
        ocupado.headers["Cache-Control"] = "no-store"
        return ocupado
    cabeceras = {
        "Cache-Control": CACHE_DE_LA_IMAGEN,
        "Cross-Origin-Resource-Policy": "cross-origin",
        "X-Robots-Tag": "noindex",
    }
    if cabeza:
        return _cabeza(respuesta.datos, cabeceras)
    return Response(content=respuesta.datos, media_type="image/png", headers=cabeceras)


def _cabeza(datos: bytes | None, cabeceras: dict[str, str]) -> Response:
    """
    El HEAD, sin pintar ni cuerpo: con el largo del GET si ya estaba pintada; en frío, sin
    `Content-Length` (Starlette pondría un 0, que sería mentira).
    """
    if datos is not None:
        cabeceras = cabeceras | {"Content-Length": str(len(datos))}
    respuesta = Response(status_code=status.HTTP_200_OK, media_type="image/png", headers=cabeceras)
    if datos is None:
        del respuesta.headers["content-length"]
    return respuesta
