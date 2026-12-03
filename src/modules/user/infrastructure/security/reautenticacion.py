"""
La marca de «autenticado hace poco» para vincular o desvincular un proveedor (BE #753,
punto 2; desvincular desde el 8 nov 2026; Apple desde ADR-060).

Una cookie firmada, httpOnly, de 5 minutos y atada al usuario, solo para las rutas de
/auth (Google y Apple: antes solo /auth/google). La deja POST /auth/reauthenticate con la
contraseña actual y la gasta el vínculo o la desvinculación al empezar: sirve para una
sola acción, también si falla. Sin migración: lo gastado vive en memoria, como
el freno del login (un proceso; un reinicio solo deja usar otra vez una marca de menos
de 5 minutos).
"""

import threading
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Response

from src.config.settings import settings
from src.shared.domain.services.instante_utc import ahora_en_utc
from src.shared.infrastructure.security.cookie_handler import is_production

COOKIE = "reauth_token"
RUTA = "/api/v1/auth"
# La de antes del ADR-060: una marca puesta ahí antes de desplegar se borra también
RUTA_ANTERIOR = "/api/v1/auth/google"
DURACION = timedelta(minutes=5)
_PROPOSITO = "google-link"

_gastadas: dict[str, datetime] = {}
_cerrojo = threading.Lock()


def emite(user_id: str, dura: timedelta = DURACION) -> str:
    """Una marca nueva para ese usuario."""
    ahora = ahora_en_utc()
    datos = {
        "sub": user_id,
        "aud": _PROPOSITO,
        "jti": uuid.uuid4().hex,
        "iat": ahora,
        "exp": ahora + dura,
    }
    return jwt.encode(datos, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def _lee(token: str | None, user_id: str) -> dict | None:
    """Los datos de una marca firmada, sin caducar, de ese usuario; si no, None."""
    if not token:
        return None
    try:
        datos = jwt.decode(
            token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM], audience=_PROPOSITO
        )
    except jwt.InvalidTokenError:
        return None
    if datos.get("sub") != user_id or not datos.get("jti"):
        return None
    return datos


def gasta_si_vale(token: str | None, user_id: str) -> bool:
    """
    Si la marca es de ese usuario, no ha caducado y no se ha usado, la gasta y dice
    True. Comprobar y gastar van juntos bajo el cerrojo (code-review): en dos pasos, dos
    vínculos a la vez pasaban los dos. Lo gastado que haya caducado se olvida.
    """
    datos = _lee(token, user_id)
    if datos is None:
        return False
    ahora = ahora_en_utc()
    with _cerrojo:
        if datos["jti"] in _gastadas:
            return False
        for jti in [j for j, hasta in _gastadas.items() if hasta < ahora]:
            del _gastadas[jti]
        _gastadas[datos["jti"]] = datetime.fromtimestamp(datos["exp"], UTC)
    return True


def pon_la_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=COOKIE,
        value=token,
        max_age=int(DURACION.total_seconds()),
        path=RUTA,
        httponly=True,
        secure=is_production(),
        samesite="strict",
    )


def borra_la_cookie(response: Response) -> None:
    for ruta in (RUTA, RUTA_ANTERIOR):
        response.delete_cookie(
            key=COOKIE, path=ruta, httponly=True, secure=is_production(), samesite="strict"
        )
