"""
De quién es una petición, según su access token: una sola regla (BE #273).

La usan la clave de los límites por usuario y el log de cada 429. El token se verifica
(firma, caducidad y tipo) con la misma función que `get_current_user`: sin verificar,
cualquiera podría poner el `sub` que quisiera.
"""

from starlette.requests import Request

from src.shared.infrastructure.security.cookie_handler import read_access_token
from src.shared.infrastructure.security.jwt_handler import verify_access_token


def usuario_del_acceso(request: Request) -> str | None:
    """El id del usuario del access token válido, o None sin uno."""
    token = read_access_token(request)
    payload = verify_access_token(token) if token else None
    sub = payload.get("sub") if payload else None
    return str(sub) if sub else None
