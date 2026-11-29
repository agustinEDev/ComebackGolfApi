"""
Cookie Handler para Autenticación con httpOnly Cookies.

Este módulo centraliza la configuración de cookies de autenticación seguras
para proteger contra ataques XSS (Cross-Site Scripting) y CSRF.

OWASP A01: Broken Access Control
OWASP A02: Cryptographic Failures

Arquitectura:
- Capa: Infrastructure (Shared)
- Responsabilidad: Gestión de cookies HTTP seguras
- Patrón: Helper/Utility
"""

import logging

from fastapi import Request, Response

from src.config.arranque_seguro import en_desarrollo_declarado
from src.shared.infrastructure.http.dominio_de_las_cookies import (
    dominio_de_la_peticion,
)

logger = logging.getLogger(__name__)

# Nombres de las cookies
COOKIE_NAME = "access_token"  # Access token (15 min)
REFRESH_COOKIE_NAME = "refresh_token"  # Refresh token (7 días)
CSRF_COOKIE_NAME = "csrf_token"  # CSRF token (15 min) - v1.13.0

# Las de sesión, solo para el host de la API en producción (auditoría v2, V-08): con
# `Domain=.comebackgolf.com` el navegador las mandaba también a `www` y a cualquier otro
# subdominio. El prefijo `__Host-` obliga al navegador a guardarlas sin Domain, con Secure
# y Path=/. En desarrollo (sin HTTPS, donde no se admite) siguen como siempre. La de CSRF
# no cambia: la web tiene que leerla. Las viejas se borran al poner las nuevas, y la de
# refresh vieja vale una vez para pasar a las nuevas sin cerrar la sesión de nadie.
PREFIJO_DE_HOST = "__Host-"

# Tiempos de expiración (deben coincidir con la expiración de los JWT)
COOKIE_MAX_AGE = 900  # 15 minutos (access token reducido desde 1 hora)
REFRESH_COOKIE_MAX_AGE = 604800  # 7 días en segundos (refresh token)
CSRF_COOKIE_MAX_AGE = 900  # 15 minutos (csrf token - v1.13.0)


def is_production() -> bool:
    """
    Detecta si la aplicación está corriendo en producción.

    El mismo criterio que el arranque (auditoría de la fase 6, B-09): solo es
    desarrollo lo que ENVIRONMENT declara expresamente como `development`; un valor
    ausente o mal escrito cuenta como producción y las cookies salen `Secure`.

    Returns:
        False solo con ENVIRONMENT=development; True en cualquier otro caso
    """
    return not en_desarrollo_declarado()


def get_cookie_domain() -> str | None:
    """
    El dominio para las cookies de la petición en curso.

    `COOKIE_DOMAIN` es una lista (`.comebackgolf.com,<el dominio viejo>`) y de ella
    sale el que corresponde al Host por el que llegó la petición; el primero, si no
    corresponde a ninguno o no hay petición (ADR-056). Vacío en local: sin dominio.

    El punto inicial es el que deja leer la cookie desde `www`: sin él solo valdría
    para `api`, y el front no podría leer la de CSRF.

    Returns:
        El dominio con su punto inicial, o None si no hay ninguno configurado
    """
    return dominio_de_la_peticion()


def nombre_de_la_cookie_de_acceso() -> str:
    """`__Host-access_token` en producción; `access_token` en desarrollo (V-08)."""
    return f"{PREFIJO_DE_HOST}{COOKIE_NAME}" if is_production() else COOKIE_NAME


def nombre_de_la_cookie_de_refresh() -> str:
    """`__Host-refresh_token` en producción; `refresh_token` en desarrollo (V-08)."""
    return f"{PREFIJO_DE_HOST}{REFRESH_COOKIE_NAME}" if is_production() else REFRESH_COOKIE_NAME


def _dominio_de_la_sesion() -> str | None:
    """Sin Domain en producción (lo exige `__Host-`); el de siempre en desarrollo."""
    return None if is_production() else get_cookie_domain()


def _borra_la_vieja(response: Response, nombre: str) -> None:
    """
    En producción, borra la cookie de sesión de antes de V-08 (`nombre` sin prefijo, en
    el dominio padre): si no, el navegador la seguiría mandando a `www` hasta caducar.
    """
    dominio = get_cookie_domain()
    if not is_production() or dominio is None:
        return
    response.delete_cookie(
        key=nombre, path="/", httponly=True, secure=True, samesite="lax", domain=dominio
    )


def set_auth_cookie(response: Response, token: str) -> None:
    """
    Establece una cookie httpOnly con el JWT de autenticación.

    Esta función configura una cookie segura con los siguientes parámetros:

    Parámetros de Seguridad:
    - httponly=True: Previene acceso desde JavaScript (protección XSS)
    - secure=True/False: Solo HTTPS en producción, HTTP permitido en desarrollo
    - samesite="lax": Protección contra CSRF, permite navegación normal
    - max_age=3600: Expira en 1 hora (igual que el JWT)
    - path="/": Cookie disponible en toda la aplicación

    Args:
        response: Objeto Response de FastAPI donde se añadirá la cookie
        token: JWT token a almacenar en la cookie

    Example:
        >>> from fastapi import Response
        >>> response = Response()
        >>> set_auth_cookie(response, "eyJhbGciOiJIUzI1...")
        >>> # Cookie añadida a response.headers["Set-Cookie"]

    Security Notes:
        - httponly=True: JavaScript NO puede leer la cookie (previene XSS)
        - secure=True (producción): Cookie solo se envía por HTTPS
        - secure=False (desarrollo): Permite HTTP en localhost
        - samesite="lax": Balancea seguridad y usabilidad
          * Previene CSRF en la mayoría de casos
          * Permite navegación normal (GET requests desde enlaces)
          * Para máxima seguridad usar "strict" (puede afectar UX)

    OWASP Compliance:
        - A01: Broken Access Control → httpOnly previene robo de tokens
        - A02: Cryptographic Failures → secure=True fuerza cifrado HTTPS
        - A07: Authentication Failures → Configuración segura de sesión
    """
    response.set_cookie(
        key=nombre_de_la_cookie_de_acceso(),
        value=token,
        httponly=True,  # ✅ Protección XSS: No accesible desde JavaScript
        secure=is_production(),  # ✅ HTTPS en producción, HTTP en desarrollo
        samesite="lax",  # ✅ Protección CSRF moderada
        max_age=COOKIE_MAX_AGE,  # ✅ Expira en 15 minutos
        path="/",  # ✅ Disponible en toda la app
        domain=_dominio_de_la_sesion(),  # ✅ Solo el host de la API en producción (V-08)
    )
    _borra_la_vieja(response, COOKIE_NAME)


def delete_auth_cookie(response: Response) -> None:
    """
    Elimina la cookie de autenticación (logout).

    Esta función invalida la cookie estableciendo su valor vacío y
    expiración en 0 (eliminación inmediata).

    Args:
        response: Objeto Response de FastAPI donde se eliminará la cookie

    Example:
        >>> from fastapi import Response
        >>> response = Response()
        >>> delete_auth_cookie(response)
        >>> # Cookie eliminada del navegador

    Note:
        Esta función solo elimina la cookie del lado del cliente.
        El token JWT en sí sigue siendo técnicamente válido hasta su expiración.
        Para invalidación completa, se requeriría una blacklist de tokens (Fase 2).
    """
    response.delete_cookie(
        key=nombre_de_la_cookie_de_acceso(),
        path="/",  # Mismo path que al crear la cookie
        httponly=True,  # Mismo httponly que al crear
        secure=is_production(),  # Mismo secure que al crear
        samesite="lax",  # Mismo samesite que al crear
        domain=_dominio_de_la_sesion(),  # Mismo domain que al crear
    )
    _borra_la_vieja(response, COOKIE_NAME)


def read_access_token(request: Request) -> str | None:
    """
    Lee el access token de una petición: solo la cookie httpOnly.

    Desde la 2.58.0 (F-03) la cabecera Authorization: Bearer no cuenta: el front
    no la manda, y un token que JavaScript pudiera leer es lo que se quiere evitar.

    Es la única regla de dónde viene el token: la usan get_current_user para
    autenticar, el rate limit para saber de quién es la petición, el CSRF y Sentry,
    así que todos ven siempre al mismo usuario (BE #273).

    Returns:
        El token, o None si no hay cookie
    """
    # En producción, solo la nueva (V-08): la vieja caduca en 15 minutos y el front
    # refresca, y el refresh sí acepta la vieja una vez
    return request.cookies.get(nombre_de_la_cookie_de_acceso()) or None


def read_refresh_token(request: Request) -> str | None:
    """
    Lee el refresh token de una petición: la cookie httpOnly de refresh.

    En producción manda la nueva (`__Host-refresh_token`); si no está, vale la vieja del
    dominio padre, para pasar a las nuevas sin cerrar la sesión de nadie (V-08). La usan
    el refresco, el logout, el CSRF y el rate limit: todos ven la misma sesión.

    TEMPORAL (ADR-056): aceptar la vieja se quita en la primera release que salga 8 días
    o más después de la que lo trajo (el refresh dura 7), como dice
    `docs/pendientes-de-release.md`. Mientras tanto, cada uso se apunta en el log.

    Returns:
        El token, o None si no hay cookie
    """
    nuevo = request.cookies.get(nombre_de_la_cookie_de_refresh())
    if nuevo:
        return nuevo
    if is_production():
        viejo = request.cookies.get(REFRESH_COOKIE_NAME) or None
        if viejo:
            # WARNING y no INFO: la app no configura el log y un INFO no saldría en Render,
            # y esta línea es la que dice cuándo se puede quitar la transición
            logger.warning("Legacy refresh cookie accepted (V-08 migration, ADR-056)")
        return viejo
    return None


# =============================================================================
# Refresh Token Cookie Handlers (Session Timeout - v1.8.0)
# =============================================================================


def set_refresh_token_cookie(
    response: Response, refresh_token: str, max_age: int | None = None
) -> None:
    """
    Establece una cookie httpOnly con el refresh token JWT.

    El refresh token tiene mayor duración (7 días) y se usa exclusivamente
    para renovar access tokens, no para acceder a recursos.

    Parámetros de Seguridad:
    - httponly=True: Previene acceso desde JavaScript (protección XSS)
    - secure=True/False: Solo HTTPS en producción, HTTP permitido en desarrollo
    - samesite="lax": Protección contra CSRF, permite navegación normal
    - max_age=604800: Expira en 7 días (igual que el refresh token JWT)
    - path="/": Cookie disponible en toda la aplicación

    Args:
        response: Objeto Response de FastAPI donde se añadirá la cookie
        refresh_token: Refresh token JWT a almacenar en la cookie
        max_age: Lo que le queda en segundos; por defecto, 7 días (el login). Un token
            rotado dura lo que le quede a su sesión, no 7 días más (F-02)

    Example:
        >>> from fastapi import Response
        >>> response = Response()
        >>> set_refresh_token_cookie(response, "eyJhbGciOiJIUzI1...")
        >>> # Cookie refresh_token añadida a response.headers["Set-Cookie"]

    Security Notes:
        - httponly=True: JavaScript NO puede leer la cookie (previene XSS)
        - Mayor duración que access token (7 días vs 15 min)
        - Solo usado en endpoint /refresh-token (no en requests normales)

    OWASP Compliance:
        - A01: Broken Access Control → httpOnly previene robo de tokens
        - A02: Cryptographic Failures → secure=True fuerza cifrado HTTPS
        - A07: Authentication Failures → Session timeout con refresh pattern
    """
    response.set_cookie(
        key=nombre_de_la_cookie_de_refresh(),
        value=refresh_token,
        httponly=True,  # ✅ Protección XSS
        secure=is_production(),  # ✅ HTTPS en producción
        samesite="lax",  # ✅ Protección CSRF
        max_age=REFRESH_COOKIE_MAX_AGE if max_age is None else max_age,
        path="/",  # ✅ Disponible en toda la app
        domain=_dominio_de_la_sesion(),  # ✅ Solo el host de la API en producción (V-08)
    )
    _borra_la_vieja(response, REFRESH_COOKIE_NAME)


def delete_refresh_token_cookie(response: Response) -> None:
    """
    Elimina la cookie de refresh token (logout).

    Esta función invalida la cookie estableciendo su valor vacío y
    expiración en 0 (eliminación inmediata).

    Args:
        response: Objeto Response de FastAPI donde se eliminará la cookie

    Example:
        >>> from fastapi import Response
        >>> response = Response()
        >>> delete_refresh_token_cookie(response)
        >>> # Cookie refresh_token eliminada del navegador

    Note:
        Esta función solo elimina la cookie del lado del cliente.
        El refresh token en BD debe ser revocado por LogoutUserUseCase.
    """
    response.delete_cookie(
        key=nombre_de_la_cookie_de_refresh(),
        path="/",  # Mismo path que al crear la cookie
        httponly=True,  # Mismo httponly que al crear
        secure=is_production(),  # Mismo secure que al crear
        samesite="lax",  # Mismo samesite que al crear
        domain=_dominio_de_la_sesion(),  # Mismo domain que al crear
    )
    _borra_la_vieja(response, REFRESH_COOKIE_NAME)


# =============================================================================
# CSRF Token Cookie Handlers (CSRF Protection - v1.13.0)
# =============================================================================


def set_csrf_cookie(response: Response, csrf_token: str) -> None:
    """
    Establece una cookie NO httpOnly con el token CSRF.

    El token CSRF debe ser accesible desde JavaScript (httpOnly=False)
    para que el frontend pueda leerlo y enviarlo en el header X-CSRF-Token.
    Esta es la estrategia de doble envío (double-submit cookie).

    Parámetros de Seguridad:
    - httponly=False: DEBE ser accesible desde JavaScript (requerido para CSRF)
    - secure=True/False: Solo HTTPS en producción, HTTP permitido en desarrollo
    - samesite="lax": Protección contra CSRF, permite navegación normal
    - max_age=900: Expira en 15 minutos (igual que access token)
    - path="/": Cookie disponible en toda la aplicación

    Args:
        response: Objeto Response de FastAPI donde se añadirá la cookie
        csrf_token: Token CSRF de 256 bits a almacenar en la cookie

    Example:
        >>> from fastapi import Response
        >>> response = Response()
        >>> set_csrf_cookie(response, "abc123...")
        >>> # Cookie csrf_token añadida (httpOnly=False)

    Security Notes:
        - httponly=False: JavaScript PUEDE leer la cookie (requerido para double-submit)
        - El atacante NO puede leer cookies de otro dominio (Same-Origin Policy)
        - El middleware valida que cookie == header (atacante no puede agregar header)

    OWASP Compliance:
        - A01: Broken Access Control → Double-submit previene CSRF
        - A07: Authentication Failures → Token único por sesión
    """
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,  # ✅ Accesible desde JavaScript (REQUERIDO)
        secure=is_production(),  # ✅ HTTPS en producción
        samesite="lax",  # ✅ Protección CSRF adicional
        max_age=CSRF_COOKIE_MAX_AGE,  # ✅ Expira en 15 minutos
        path="/",  # ✅ Disponible en toda la app
        domain=get_cookie_domain(),  # ✅ Cross-subdomain support (www ↔ api)
    )


def delete_csrf_cookie(response: Response) -> None:
    """
    Elimina la cookie de CSRF token (logout).

    Esta función invalida la cookie estableciendo su valor vacío y
    expiración en 0 (eliminación inmediata).

    Args:
        response: Objeto Response de FastAPI donde se eliminará la cookie

    Example:
        >>> from fastapi import Response
        >>> response = Response()
        >>> delete_csrf_cookie(response)
        >>> # Cookie csrf_token eliminada del navegador

    Note:
        Esta función solo elimina la cookie del lado del cliente.
        El token CSRF no se almacena en base de datos (es stateless).
    """
    response.delete_cookie(
        key=CSRF_COOKIE_NAME,
        path="/",  # Mismo path que al crear la cookie
        httponly=False,  # Mismo httponly que al crear
        secure=is_production(),  # Mismo secure que al crear
        samesite="lax",  # Mismo samesite que al crear
        domain=get_cookie_domain(),  # Mismo domain que al crear
    )


# =============================================================================
# Device ID Cookie Handlers (Device Identification - v2.0.4)
# =============================================================================

DEVICE_ID_COOKIE_NAME = "device_id"  # Device identifier (1 year)
DEVICE_ID_COOKIE_MAX_AGE = 31536000  # 1 year in seconds


# La cookie del dispositivo guarda los de hasta 5 cuentas del mismo navegador,
# separados por puntos y el último usado delante (BE #737): con uno solo, entrar
# con otra cuenta lo pisaba y la primera estrenaba dispositivo al volver


def set_device_id_cookie(response: Response, device_id: str) -> None:
    """
    Establece una cookie httpOnly con el device_id (UUID).

    El device_id es un identificador único y persistente del dispositivo
    que reemplaza la identificación por IP (que causaba duplicados con IPs dinámicas).
    La cookie persiste 1 año para identificar el mismo dispositivo entre sesiones.

    Parámetros de Seguridad:
    - httponly=True: Previene acceso desde JavaScript (protección XSS)
    - secure=True/False: Solo HTTPS en producción, HTTP permitido en desarrollo
    - samesite="lax": Protección contra CSRF, permite navegación normal
    - max_age=31536000: Expira en 1 año (identificador persistente)
    - path="/": Cookie disponible en toda la aplicación

    Args:
        response: Objeto Response de FastAPI donde se añadirá la cookie
        device_id: UUID del dispositivo (UserDevice.id)

    Example:
        >>> from fastapi import Response
        >>> response = Response()
        >>> set_device_id_cookie(response, "550e8400-e29b-41d4-a716-446655440000")
        >>> # Cookie device_id añadida (persiste 1 año)

    Security Notes:
        - httponly=True: JavaScript NO puede leer el device_id (previene XSS)
        - El device_id no contiene información sensible (solo UUID)
        - Validación de ownership en cada request (device.user_id == jwt.user_id)

    OWASP Compliance:
        - A01: Broken Access Control → httpOnly previene robo de identificadores
        - A07: Authentication Failures → Device binding para session management
    """
    response.set_cookie(
        key=DEVICE_ID_COOKIE_NAME,
        value=device_id,
        httponly=True,  # ✅ Protección XSS
        secure=is_production(),  # ✅ HTTPS en producción
        samesite="lax",  # ✅ Protección CSRF
        max_age=DEVICE_ID_COOKIE_MAX_AGE,  # ✅ Expira en 1 año
        path="/",  # ✅ Disponible en toda la app
        domain=get_cookie_domain(),  # ✅ Cross-subdomain support (www ↔ api)
    )


def get_device_id_cookie_name() -> str:
    """
    Retorna el nombre de la cookie de device_id.

    Útil para extraer el device_id desde las cookies en endpoints.

    Returns:
        Nombre de la cookie de device_id (constante DEVICE_ID_COOKIE_NAME)

    Example:
        >>> get_device_id_cookie_name()
        'device_id'
    """
    return DEVICE_ID_COOKIE_NAME
