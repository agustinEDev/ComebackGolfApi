"""
Google OAuth Service - Infrastructure Layer

Implementación del servicio de Google OAuth usando httpx.
Intercambia authorization codes por información del usuario.
"""

import ipaddress
import logging
from urllib.parse import urlsplit, urlunsplit

import httpx

from src.config.settings import settings
from src.modules.user.application.ports.google_oauth_service_interface import (
    GoogleUserInfo,
    IGoogleOAuthService,
)
from src.shared.infrastructure.http.dominio_de_las_cookies import (
    url_del_sitio_de_la_peticion,
)
from src.shared.infrastructure.listas import en_lista

logger = logging.getLogger(__name__)


GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"  # nosec B105 - not a password, it's the Google OAuth endpoint URL
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
HTTP_OK = 200

# La ruta de retorno de la app de las tiendas (ADR-058): la reclama la app con un App
# Link, y por eso no puede ser la de la web. Fija: del cliente solo llega un sí o un no
VUELTA_DE_LA_APP = "/auth/google/app-callback"


_PUERTO_POR_DEFECTO = {"http": 80, "https": 443}


def vuelta_de_la_app(url_del_sitio: str | None) -> str | None:
    """
    La dirección de retorno de la app, en el mismo sitio que la de la web.

    Del sitio queda su origen, escrito como lo escribe un navegador (el front la
    calcula igual, y Google compara las dos letra a letra): esquema y host en
    minúsculas, y el puerto solo si no es el del esquema. La ruta es la de la app, sin
    consulta ni fragmento.

    Args:
        url_del_sitio: La dirección de retorno configurada para ese front

    Returns:
        La de la app; lo recibido tal cual si no es una URL http(s) con host y sin
        usuario ni contraseña (solo pasa en desarrollo, donde no se valida al
        arrancar: no se inventa un sitio, y Google rechazará el canje)
    """
    if not url_del_sitio:
        return url_del_sitio
    try:
        partes = urlsplit(url_del_sitio)
        puerto = partes.port
    except ValueError:
        return url_del_sitio
    host = partes.hostname
    if (
        partes.scheme not in _PUERTO_POR_DEFECTO
        or not host
        # Con «@» hay usuario (aunque vacío): cubre también la contraseña
        or partes.username is not None
    ):
        return url_del_sitio
    if ":" in host:
        # Una IPv6: el navegador la escribe comprimida ([0:0:0:0:0:0:0:1] es [::1]).
        # Mal escrita no llega aquí (`urlsplit` ya la rechazó arriba). Con zona
        # («%eth0») no es una dirección de retorno, y `IPv6Address` la admitiría
        if "%" in host:
            return url_del_sitio
        host = f"[{ipaddress.IPv6Address(host).compressed}]"
    if puerto is not None and puerto != _PUERTO_POR_DEFECTO[partes.scheme]:
        host = f"{host}:{puerto}"
    return urlunsplit((partes.scheme, host, VUELTA_DE_LA_APP, "", ""))


class GoogleOAuthService(IGoogleOAuthService):
    """
    Implementación de IGoogleOAuthService usando httpx.

    Flujo:
    1. POST a Google token endpoint para intercambiar code por access_token
    2. GET a Google userinfo endpoint para obtener datos del usuario
    """

    async def exchange_code_for_user_info(
        self, authorization_code: str, code_verifier: str, from_app: bool = False
    ) -> GoogleUserInfo:
        """
        Intercambia un authorization code de Google por información del usuario.

        Args:
            authorization_code: Código de Google OAuth
            code_verifier: El verifier PKCE (RFC 7636), obligatorio desde la 2.58.0. Va
                a Google, que rechaza el canje si no casa con el code_challenge de la
                petición del código: el mismo error que un código malo
            from_app: El código se pidió desde la app de las tiendas, con su propia
                dirección de retorno (ADR-058)

        Returns:
            GoogleUserInfo con datos del usuario

        Raises:
            ValueError: Si el código es inválido, expirado, Google API falla o falta su configuración
        """
        # Sin credenciales (o solo espacios), Google lo rechazaría igual: ni se le llama
        # (los tests nunca llaman a Google, lleve lo que lleve el .env)
        if not settings.GOOGLE_CLIENT_ID.strip() or not settings.GOOGLE_CLIENT_SECRET.strip():
            logger.warning("Google sign-in is not configured: code not exchanged")
            raise ValueError("Google sign-in is not configured")
        # La del front desde el que se entra: Google exige la misma con la que se
        # pidió el código, y hay una por dominio (ADR-056). Desde la app, la suya en
        # ese mismo sitio (ADR-058)
        redirect_uri = url_del_sitio_de_la_peticion(en_lista(settings.GOOGLE_REDIRECT_URI))
        if from_app:
            redirect_uri = vuelta_de_la_app(redirect_uri)

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                # 1. Exchange code for tokens
                datos = {
                    "code": authorization_code,
                    "client_id": settings.GOOGLE_CLIENT_ID,
                    "client_secret": settings.GOOGLE_CLIENT_SECRET,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                    "code_verifier": code_verifier,
                }
                token_response = await client.post(GOOGLE_TOKEN_URL, data=datos)

                if token_response.status_code != HTTP_OK:
                    # Con `from_app`: si falta dar de alta en Google la dirección de la
                    # app, falla solo la app, y aquí se ve cuál de las dos fue
                    logger.warning(
                        f"Google token exchange failed (from_app={from_app}): "
                        f"{token_response.status_code} - {token_response.text[:200]}"
                    )
                    raise ValueError("Invalid or expired Google authorization code")

                token_data = token_response.json()
                access_token = token_data.get("access_token")
                if not access_token:
                    raise ValueError("Google did not return an access token")

                # 2. Get user info
                userinfo_response = await client.get(
                    GOOGLE_USERINFO_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                )

                if userinfo_response.status_code != HTTP_OK:
                    logger.warning(
                        f"Google userinfo request failed: {userinfo_response.status_code}"
                    )
                    raise ValueError("Failed to retrieve user information from Google")

                userinfo = userinfo_response.json()

                google_user_id = userinfo.get("sub")
                email = userinfo.get("email")
                if not google_user_id or not email:
                    raise ValueError("Google user info is missing required fields (sub, email)")

                first_name, last_name = self._resolve_names(userinfo, email)

                return GoogleUserInfo(
                    google_user_id=google_user_id,
                    email=email,
                    first_name=first_name,
                    last_name=last_name,
                    # Solo el booleano: bool("false") es True, y el alta y el vínculo
                    # por correo dependen de esto
                    email_verified=userinfo.get("email_verified") is True,
                    picture_url=userinfo.get("picture"),
                )
        except ValueError:
            raise
        except (httpx.RequestError, httpx.TimeoutException) as exc:
            logger.warning(f"Google OAuth network error: {exc}")
            raise ValueError(f"Failed to communicate with Google OAuth service: {exc}") from exc

    @staticmethod
    def _resolve_names(userinfo: dict, email: str) -> tuple[str, str]:
        """
        Nombre y apellido de un perfil de Google, que no siempre los trae.

        Google manda `given_name` y `family_name` solo cuando la cuenta tiene
        el nombre estructurado. Una cuenta con un solo nombre manda `name` y
        nada más, y antes eso se guardaba como cadena vacía: el registro se
        cerraba con el nombre en blanco y el cliente rechazaba la respuesta al
        pintarla, así que la cuenta quedaba creada y **sin poder entrar nunca**
        —el siguiente intento la encuentra por su cuenta de Google y devuelve
        el mismo nombre vacío—.

        Se cae primero a `name`, partiéndolo en nombre y apellidos, y en último
        término a la parte local del email: un dato real del usuario, no uno
        inventado, y que además va a corregir en el acto, porque un registro
        nuevo aterriza en «completar perfil».
        """
        given = (userinfo.get("given_name") or "").strip()
        family = (userinfo.get("family_name") or "").strip()
        if given and family:
            return given, family

        # "Ada Lovelace King" → nombre "Ada", apellidos "Lovelace King"
        full_name_parts = (userinfo.get("name") or "").split()
        if not given and full_name_parts:
            given = full_name_parts[0]
        if not family and len(full_name_parts) > 1:
            family = " ".join(full_name_parts[1:])

        # El email ya viene validado como no vacío, pero un local vacío
        # ("@dominio") dejaría el mismo hueco que se está cerrando
        fallback = email.split("@", 1)[0].strip() or "Usuario"
        return given or fallback, family or fallback
