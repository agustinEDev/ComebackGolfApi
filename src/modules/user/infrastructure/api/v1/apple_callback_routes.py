"""
La vuelta de Apple (ADR-060): POST /auth/apple/callback y /auth/apple/app-callback.

Apple vuelve con un POST de formulario (`response_mode=form_post`) desde
appleid.apple.com: sin cookie ni cabecera CSRF nuestras, así que están exentas del CSRF.
No dan sesión ni tocan la base de datos: comprueban la forma del `state`, sellan el
código (y el nombre, la primera vez) en un ticket de 5 minutos y responden SIEMPRE 303
al front del sitio por el que llegó la petición (ADR-055):

    <front>/auth/apple/callback?ticket=…&state=…        (o /auth/apple/app-callback)
    <front>/auth/apple/callback?error=…&state=…          (Apple dio un error, o un campo
                                                          falta o no cabe)
    <front>/auth/apple/callback?error=generic            (state que no vale, o formulario
                                                          ilegible: sin state)

`error` es solo `user_cancelled_authorize` o `generic`. El front comprueba el `state`
contra el que guardó y manda el ticket con su nonce a POST /auth/apple (o /apple/link).
Nada de lo que trae Apple (código, id_token, nombre, state) va al log.
"""

import json
import re
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import RedirectResponse
from starlette.datastructures import FormData

from src.config.dependencies import get_sello_de_vuelta
from src.config.rate_limit import APPLE_CALLBACK_LIMIT, get_client_identifier, limiter
from src.config.settings import settings
from src.modules.user.application.ports.sello_de_vuelta_port import ISelloDeVuelta
from src.modules.user.infrastructure.api.v1.apple_activado import apple_activado
from src.shared.infrastructure.http.dominio_de_las_cookies import web_de_la_peticion

router = APIRouter(dependencies=[Depends(apple_activado)])

# flujo:nonce, el nonce de 32 hexadecimales en minúscula, con «.app» si salió de la app
# de Android (y solo entonces: vuelve por /app-callback)
PATRON_DEL_STATE = re.compile(r"(login|link):[0-9a-f]{32}(\.app)?")
MARCA_DE_LA_APP = ".app"
# Lo que se lee de cada campo, como mucho. El código, lo que admite el sello; el
# id_token no se usa (el canje trae el suyo), solo se acota
TOPE_DEL_CODIGO = 512
TOPE_DEL_STATE = 64
TOPE_DEL_USUARIO = 1024
TOPE_DEL_ID_TOKEN = 4096
TOPE_DEL_ERROR = 64
TOPE_DEL_NOMBRE = 100
# Un código de Apple: ASCII imprimible, sin espacios
PATRON_DEL_CODIGO = re.compile(r"[\x21-\x7e]+")
CAMPOS_ADMITIDOS = 8

USUARIO_CANCELO = "user_cancelled_authorize"
ERROR_GENERICO = "generic"

PAGINA_DE_LA_WEB = "/auth/apple/callback"
PAGINA_DE_LA_APP = "/auth/apple/app-callback"

_DESCRIPCION_DEL_FORMULARIO: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "application/x-www-form-urlencoded": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "code": {"type": "string", "maxLength": TOPE_DEL_CODIGO},
                        "id_token": {"type": "string", "maxLength": TOPE_DEL_ID_TOKEN},
                        "state": {"type": "string", "maxLength": TOPE_DEL_STATE},
                        "user": {
                            "type": "string",
                            "maxLength": TOPE_DEL_USUARIO,
                            "description": "JSON de Apple, solo la primera vez (nombre)",
                        },
                        "error": {"type": "string", "maxLength": TOPE_DEL_ERROR},
                    },
                }
            }
        },
    }
}
_RESPUESTAS: dict[int | str, dict[str, Any]] = {
    303: {
        "description": (
            "Siempre: al front, con `ticket` y `state`, o con `error` "
            "(user_cancelled_authorize o generic) y el `state` si era válido"
        )
    },
    404: {"description": "Apple no está configurado"},
    429: {"description": "Demasiadas vueltas desde esta red"},
}


def _texto(formulario: FormData, campo: str, tope: int) -> str | None:
    """
    El campo, si es texto y no pasa del tope; None si no está.

    Raises:
        ValueError: Si es un fichero o pasa del tope
    """
    valor = formulario.get(campo)
    if valor is None:
        return None
    if not isinstance(valor, str) or len(valor) > tope:
        raise ValueError("Unexpected Apple return field")
    return valor


def _state_valido(state: str | None, *, from_app: bool) -> str | None:
    """El state si tiene la forma exacta, con «.app» solo y siempre por la vuelta de la
    app; si no, None."""
    if (
        state is not None
        and PATRON_DEL_STATE.fullmatch(state) is not None
        and state.endswith(MARCA_DE_LA_APP) == from_app
    ):
        return state
    return None


def _nombre(usuario: str | None) -> tuple[str | None, str | None]:
    """
    Nombre y apellidos del JSON `user` de Apple (solo la primera vez). Del correo de ese
    JSON no se hace caso: el que vale es el del id_token. Lo que no sea un nombre que
    quepa se descarta, sin rechazar la vuelta: sin él, el front pide completar el perfil.
    """
    if not usuario:
        return None, None
    try:
        datos = json.loads(usuario)
    except ValueError:
        return None, None
    nombre = datos.get("name") if isinstance(datos, dict) else None
    if not isinstance(nombre, dict):
        return None, None

    def _uno(clave: str) -> str | None:
        valor = nombre.get(clave)
        if isinstance(valor, str) and 0 < len(valor.strip()) <= TOPE_DEL_NOMBRE:
            return valor.strip()
        return None

    return _uno("firstName"), _uno("lastName")


def _redirige(from_app: bool, **parametros: str) -> RedirectResponse:
    """El 303 al front del sitio de la petición, sin caché ni Referer."""
    pagina = PAGINA_DE_LA_APP if from_app else PAGINA_DE_LA_WEB
    destino = f"{web_de_la_peticion(settings.FRONTEND_URL)}{pagina}?{urlencode(parametros)}"
    return RedirectResponse(
        destino,
        status_code=status.HTTP_303_SEE_OTHER,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def _ticket_o_error(
    formulario: FormData, sello: ISelloDeVuelta, *, from_app: bool
) -> dict[str, str]:
    """
    Con el state ya comprobado: el ticket, o el error que va al front.

    Raises:
        ValueError: Un campo que no es texto o no cabe
    """
    error = _texto(formulario, "error", TOPE_DEL_ERROR)
    if error is not None:
        return {"error": USUARIO_CANCELO if error == USUARIO_CANCELO else ERROR_GENERICO}
    code = _texto(formulario, "code", TOPE_DEL_CODIGO)
    _texto(formulario, "id_token", TOPE_DEL_ID_TOKEN)
    usuario = _texto(formulario, "user", TOPE_DEL_USUARIO)
    if code is None or PATRON_DEL_CODIGO.fullmatch(code) is None:
        return {"error": ERROR_GENERICO}
    first_name, last_name = _nombre(usuario)
    return {
        "ticket": sello.sella(code, from_app=from_app, first_name=first_name, last_name=last_name)
    }


async def _vuelta(request: Request, sello: ISelloDeVuelta | None, *, from_app: bool):
    """Lo común de las dos vueltas: siempre un 303."""
    try:
        formulario = await request.form(max_files=0, max_fields=CAMPOS_ADMITIDOS)
        state = _state_valido(_texto(formulario, "state", TOPE_DEL_STATE), from_app=from_app)
    except Exception:
        # Un formulario que no se deja leer (con ficheros, un campo de más) o un state que
        # no es texto o no cabe: sin state, que no se pudo comprobar
        return _redirige(from_app, error=ERROR_GENERICO)
    if state is None or sello is None:
        return _redirige(from_app, error=ERROR_GENERICO)
    # Con el state ya comprobado, cualquier otro fallo lo lleva: el front sabe de qué
    # intento es y lo cierra
    try:
        resultado = _ticket_o_error(formulario, sello, from_app=from_app)
    except ValueError:
        resultado = {"error": ERROR_GENERICO}
    return _redirige(from_app, **resultado, state=state)


@router.post(
    "/apple/callback",
    status_code=status.HTTP_303_SEE_OTHER,
    response_class=RedirectResponse,
    summary="Vuelta de Apple (web y PWA)",
    description=(
        "Apple vuelve aquí con un POST de formulario. Exenta de CSRF, sin sesión. Sella el "
        "código en un ticket de 5 minutos y responde 303 a `/auth/apple/callback` del front."
    ),
    tags=["Authentication"],
    responses=_RESPUESTAS,
    openapi_extra=_DESCRIPCION_DEL_FORMULARIO,
)
@limiter.limit(APPLE_CALLBACK_LIMIT, key_func=get_client_identifier)
async def apple_callback(
    request: Request, sello: ISelloDeVuelta | None = Depends(get_sello_de_vuelta)
):
    """La vuelta de Apple de la web y la PWA."""
    return await _vuelta(request, sello, from_app=False)


@router.post(
    "/apple/app-callback",
    status_code=status.HTTP_303_SEE_OTHER,
    response_class=RedirectResponse,
    summary="Vuelta de Apple (app de Android)",
    description=(
        "Como /apple/callback, para la app de Android: el `state` lleva «.app» y el 303 va "
        "a `/auth/apple/app-callback` del front (App Link). El ticket lo dice, para el canje."
    ),
    tags=["Authentication"],
    responses=_RESPUESTAS,
    openapi_extra=_DESCRIPCION_DEL_FORMULARIO,
)
@limiter.limit(APPLE_CALLBACK_LIMIT, key_func=get_client_identifier)
async def apple_app_callback(
    request: Request, sello: ISelloDeVuelta | None = Depends(get_sello_de_vuelta)
):
    """La vuelta de Apple de la app de Android."""
    return await _vuelta(request, sello, from_app=True)
