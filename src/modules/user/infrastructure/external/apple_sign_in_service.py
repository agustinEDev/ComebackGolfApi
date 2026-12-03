"""
Apple Sign In Service - Infrastructure Layer (ADR-060)

El canje del código y la revocación del refresh token con appleid.apple.com:

- El client secret es un JWT ES256 firmado con la clave .p8 (kid = APPLE_KEY_ID, iss =
  APPLE_TEAM_ID, aud = appleid.apple.com, sub = el client id), de una hora como mucho y
  reutilizado mientras le queden más de 5 minutos.
- El id_token se comprueba con las claves públicas de Apple (JWKS, guardadas 24 horas;
  un `kid` desconocido las vuelve a pedir, una vez, y no más de una vez cada 5 minutos;
  el mismo cliente que los avisos de Apple, uno por proceso): solo RS256, emisor Apple, audiencia
  el client id del canje, caducidad con 60 s de margen y el nonce == SHA-256 del que
  guardó el front.
- `email_verified` e `is_private_email` cuentan solo si son `true` o "true".

Nunca va al log un cuerpo, un token, un código, un correo ni el `sub`.
"""

import asyncio
import hashlib
import hmac
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from src.modules.user.application.ports.apple_sign_in_service_interface import (
    AppleRevocacionImposibleError,
    AppleSignInError,
    ClienteDeApple,
    IAppleSignInService,
)
from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.security.claves_de_apple import (
    RUTA_DE_VUELTA_DE_LA_APP,
    normaliza_la_clave_privada,
)
from src.shared.infrastructure.http.dominio_de_las_cookies import (
    url_del_sitio_de_la_peticion,
)
from src.shared.infrastructure.listas import en_lista

logger = logging.getLogger(__name__)

APPLE_ISSUER = "https://appleid.apple.com"
APPLE_TOKEN_URL = "https://appleid.apple.com/auth/token"  # nosec B105 - an endpoint URL, not a password
APPLE_REVOKE_URL = "https://appleid.apple.com/auth/revoke"
APPLE_KEYS_URL = "https://appleid.apple.com/auth/keys"

HTTP_OK = 200
TIEMPO_DE_ESPERA = 10.0  # segundos, para Apple
VIGENCIA_DEL_SECRETO = 3600  # el client secret: una hora como mucho
RENUEVA_EL_SECRETO_ANTES = 300  # se rehace si le quedan menos de 5 minutos
VIGENCIA_DE_LAS_CLAVES = 86400  # las claves públicas de Apple, 24 horas
# Ante un `kid` desconocido se vuelven a pedir, pero como mucho una vez cada 5 minutos: un
# token o un aviso inventados no hacen que la API llame a Apple cada vez (ADR-062)
ESPERA_ENTRE_RECARGAS = 300
MARGEN_DEL_RELOJ = 60  # segundos de margen en exp e iat del id_token
# El identity token de la hoja nativa, cuando hace falta: emitido hace 10 minutos como mucho,
# más el margen del reloj (MARGEN_DEL_RELOJ, 60 s): hasta 660 s de edad vale; 661, no
EDAD_MAXIMA_DEL_IDENTITY_TOKEN = 600


@dataclass(frozen=True)
class ConfiguracionDeApple:
    """Lo que hace falta para hablar con Apple (las variables APPLE_*)."""

    team_id: str
    key_id: str
    # Un secreto: fuera del repr
    private_key: str = field(repr=False)
    services_id: str
    bundle_id: str
    redirect_uris: tuple[str, ...]

    @classmethod
    def desde_settings(cls, settings: Any) -> "ConfiguracionDeApple":
        """Desde la configuración de la app (solo con Apple activado)."""
        return cls(
            team_id=settings.APPLE_TEAM_ID.strip(),
            key_id=settings.APPLE_KEY_ID.strip(),
            private_key=normaliza_la_clave_privada(settings.APPLE_PRIVATE_KEY),
            services_id=settings.APPLE_SERVICES_ID.strip(),
            bundle_id=settings.APPLE_BUNDLE_ID.strip(),
            redirect_uris=tuple(en_lista(settings.APPLE_REDIRECT_URI)),
        )


def cliente_de_las_claves() -> jwt.PyJWKClient:
    """
    Un cliente de las claves públicas de Apple: el juego entero, 24 horas, y como mucho
    una recarga cada 5 minutos por un `kid` desconocido.
    """
    return jwt.PyJWKClient(
        APPLE_KEYS_URL,
        cache_jwk_set=True,
        lifespan=VIGENCIA_DE_LAS_CLAVES,
        timeout=10,
        cooldown_duration=ESPERA_ENTRE_RECARGAS,
    )


def es_verdad(valor: object) -> bool:
    """Solo `true` o "true": `bool("false")` es True, y de esto depende el vínculo."""
    return valor is True or valor == "true"


def hash_del_nonce(raw_nonce: str) -> str:
    """Lo que Apple pone en el id_token: el SHA-256 del nonce en claro, en hexadecimal."""
    return hashlib.sha256(raw_nonce.encode("utf-8")).hexdigest()


class AppleSignInService(IAppleSignInService):
    """El adaptador de IAppleSignInService con httpx y PyJWT."""

    def __init__(
        self,
        configuracion: ConfiguracionDeApple,
        *,
        claves: jwt.PyJWKClient | None = None,
        transporte: httpx.AsyncBaseTransport | None = None,
        reloj: Callable[[], float] = time.time,
    ):
        self._config = configuracion
        clave = load_pem_private_key(configuracion.private_key.encode(), password=None)
        if not isinstance(clave, ec.EllipticCurvePrivateKey) or not isinstance(
            clave.curve, ec.SECP256R1
        ):
            raise ValueError("APPLE_PRIVATE_KEY is not an EC P-256 key")
        self._clave_privada = clave
        self._claves = claves or cliente_de_las_claves()
        self._transporte = transporte
        self._reloj = reloj
        self._secretos: dict[str, tuple[str, int]] = {}

    # --- El client secret ---

    def client_secret(self, client_id: str) -> str:
        """El JWT ES256 que hace de client secret para ese client id (cacheado)."""
        ahora = int(self._reloj())
        guardado = self._secretos.get(client_id)
        if guardado and guardado[1] - ahora > RENUEVA_EL_SECRETO_ANTES:
            return guardado[0]
        caduca = ahora + VIGENCIA_DEL_SECRETO
        secreto = jwt.encode(
            {
                "iss": self._config.team_id,
                "iat": ahora,
                "exp": caduca,
                "aud": APPLE_ISSUER,
                "sub": client_id,
            },
            self._clave_privada,
            algorithm="ES256",
            headers={"kid": self._config.key_id},
        )
        self._secretos[client_id] = (secreto, caduca)
        return secreto

    # --- El canje ---

    def _client_id(self, cliente: ClienteDeApple) -> str:
        return self._config.services_id if cliente == ClienteDeApple.WEB else self._config.bundle_id

    def _redirect_uri(self, from_app: bool) -> str:
        """La vuelta de la API por la que llegó la petición (ADR-056); la de la app si toca."""
        url = url_del_sitio_de_la_peticion(list(self._config.redirect_uris))
        if not url:
            raise AppleSignInError("Apple redirect URI is not configured")
        if not from_app:
            return url
        partes = urlsplit(url)
        return urlunsplit((partes.scheme, partes.netloc, RUTA_DE_VUELTA_DE_LA_APP, "", ""))

    def _cliente_http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=TIEMPO_DE_ESPERA, transport=self._transporte)

    async def canjea(
        self,
        code: str,
        *,
        cliente: ClienteDeApple,
        raw_nonce: str,
        from_app: bool = False,
        identity_token: str | None = None,
    ) -> IdentidadExterna:
        if not code or not raw_nonce:
            raise AppleSignInError("Apple code and nonce are required")
        if from_app and cliente != ClienteDeApple.WEB:
            raise AppleSignInError("from_app only applies to the web client")
        client_id = self._client_id(cliente)
        datos = {
            "client_id": client_id,
            "client_secret": self.client_secret(client_id),
            "code": code,
            "grant_type": "authorization_code",
        }
        if cliente == ClienteDeApple.WEB:
            datos["redirect_uri"] = self._redirect_uri(from_app)
        respuesta = await self._post(APPLE_TOKEN_URL, datos, "code exchange", cliente, from_app)
        try:
            cuerpo = respuesta.json()
        except ValueError:
            raise AppleSignInError("Apple returned an unreadable answer") from None
        id_token = cuerpo.get("id_token") if isinstance(cuerpo, dict) else None
        refresh_token = cuerpo.get("refresh_token") if isinstance(cuerpo, dict) else None
        if not isinstance(id_token, str) or not isinstance(refresh_token, str) or not refresh_token:
            raise AppleSignInError("Apple did not return the tokens")
        claims = await self._claims_del_canje(
            id_token,
            cliente=cliente,
            client_id=client_id,
            raw_nonce=raw_nonce,
            identity_token=identity_token,
        )
        # Sin correo vale para entrar con el vínculo ya hecho; sin vínculo, quien resuelve
        # la cuenta lo rechaza (APPLE_EMAIL_MISSING). Sin correo, nada está verificado
        crudo = claims.get("email")
        email = crudo.strip() if isinstance(crudo, str) and crudo.strip() else None
        return IdentidadExterna(
            provider=OAuthProvider.APPLE,
            subject=claims["sub"],
            email=email,
            email_verified=email is not None and es_verdad(claims.get("email_verified")),
            first_name="",
            last_name="",
            is_private_email=es_verdad(claims.get("is_private_email")),
            refresh_token=refresh_token,
            client_id=client_id,
        )

    async def _claims_del_canje(
        self,
        id_token: str,
        *,
        cliente: ClienteDeApple,
        client_id: str,
        raw_nonce: str,
        identity_token: str | None,
    ) -> dict[str, Any]:
        """
        Las claims del id_token del canje, con el nonce comprobado.

        Con la web el id_token del canje trae el nonce, siempre. Con la hoja nativa de iOS
        puede no traerlo: entonces el nonce se comprueba en el `identity_token` que dio la
        hoja, que tiene que pasar lo mismo (firma, emisor, audiencia el bundle id, exp,
        iat no futuro), ser del mismo `sub` y de hace 10 minutos más 60 s de margen del
        reloj como mucho (660 s). Si el del
        canje sí lo trae, se comprueba ese y el `identity_token` no hace falta.
        """
        if cliente == ClienteDeApple.WEB:
            return await self.valida_el_id_token(id_token, audiencia=client_id, raw_nonce=raw_nonce)
        claims = await self.valida_el_id_token(
            id_token, audiencia=client_id, raw_nonce=raw_nonce, exige_nonce=False
        )
        if "nonce" in claims:
            return claims
        if not identity_token:
            logger.warning("Apple identity rejected: no nonce and no identity token")
            raise AppleSignInError("Invalid Apple id_token")
        de_la_hoja = await self.valida_el_id_token(
            identity_token, audiencia=client_id, raw_nonce=raw_nonce
        )
        # La audiencia (el bundle id), la firma, el emisor, exp e iat no futuro ya los
        # comprobó valida_el_id_token en los dos. Además: del mismo usuario (un código
        # ajeno con el identity token propio no vale) y reciente
        if not hmac.compare_digest(
            str(de_la_hoja["sub"]).encode("utf-8"), str(claims["sub"]).encode("utf-8")
        ):
            logger.warning("Apple identity rejected: identity token of another subject")
            raise AppleSignInError("Invalid Apple id_token")
        iat = de_la_hoja.get("iat")
        if (
            not isinstance(iat, int | float)
            or isinstance(iat, bool)
            or self._reloj() - iat > EDAD_MAXIMA_DEL_IDENTITY_TOKEN + MARGEN_DEL_RELOJ
        ):
            logger.warning("Apple identity rejected: identity token too old")
            raise AppleSignInError("Invalid Apple id_token")
        return claims

    async def valida_el_id_token(
        self, id_token: str, *, audiencia: str, raw_nonce: str, exige_nonce: bool = True
    ) -> dict[str, Any]:
        """
        Las claims de un id_token de Apple, ya comprobado.

        Args:
            exige_nonce: Si False, un id_token sin nonce vale (el canje nativo, que lo
                comprueba en el identity token); uno CON nonce se comprueba igual

        Raises:
            AppleSignInError: Firma, algoritmo, emisor, audiencia, caducidad o nonce malos
        """
        try:
            clave = await asyncio.to_thread(self._claves.get_signing_key_from_jwt, id_token)
            claims = jwt.decode(
                id_token,
                clave.key,
                algorithms=["RS256"],
                audience=audiencia,
                issuer=APPLE_ISSUER,
                leeway=MARGEN_DEL_RELOJ,
                options={"require": ["iss", "aud", "exp", "iat", "sub"]},
            )
        except (jwt.PyJWTError, jwt.PyJWKClientError) as error:
            # El tipo dice qué falló (firma, audiencia, caducidad...); nunca el token
            logger.warning("Apple identity rejected: %s", type(error).__name__)
            raise AppleSignInError("Invalid Apple id_token") from None
        nonce = claims.get("nonce")
        if not exige_nonce and "nonce" not in claims:
            return self._con_sub(claims)
        if not isinstance(nonce, str) or not hmac.compare_digest(
            nonce.encode("utf-8"), hash_del_nonce(raw_nonce).encode("utf-8")
        ):
            logger.warning("Apple identity rejected: nonce mismatch")
            raise AppleSignInError("Invalid Apple id_token")
        return self._con_sub(claims)

    @staticmethod
    def _con_sub(claims: dict[str, Any]) -> dict[str, Any]:
        """Las claims, si traen un `sub` de verdad."""
        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub:
            raise AppleSignInError("Invalid Apple id_token")
        return claims

    # --- La revocación ---

    async def revoca(self, refresh_token: str, client_id: str) -> None:
        if client_id not in (self._config.services_id, self._config.bundle_id):
            raise AppleRevocacionImposibleError("Unknown Apple client id")
        if not refresh_token:
            raise AppleRevocacionImposibleError("A refresh token is required")
        cliente = (
            ClienteDeApple.WEB if client_id == self._config.services_id else ClienteDeApple.NATIVO
        )
        try:
            secreto = self.client_secret(client_id)
        except Exception as error:
            # La clave .p8 no firma: ningún reintento lo arreglará con esta configuración
            logger.warning("Apple signing key unusable: %s", type(error).__name__)
            raise AppleRevocacionImposibleError("Apple client secret unusable") from None
        datos = {
            "client_id": client_id,
            "client_secret": secreto,
            "token": refresh_token,
            "token_type_hint": "refresh_token",  # nosec B105 - an Apple API field value, not a password
        }
        await self._post(APPLE_REVOKE_URL, datos, "revoke", cliente, False)

    async def _post(
        self,
        url: str,
        datos: dict[str, str],
        que: str,
        cliente: ClienteDeApple,
        from_app: bool,
    ) -> httpx.Response:
        """Un POST de formulario a Apple; fuera de un 200, AppleSignInError. Sin cuerpos al log."""
        try:
            async with self._cliente_http() as http:
                respuesta = await http.post(url, data=datos)
        except httpx.HTTPError as error:
            logger.warning("Apple %s network error: %s", que, type(error).__name__)
            raise AppleSignInError(f"Apple {que} failed") from None
        if respuesta.status_code != HTTP_OK:
            # Con el cliente y from_app: una vuelta sin dar de alta en Apple falla solo ahí
            logger.warning(
                "Apple %s failed (client=%s, from_app=%s): HTTP %s",
                que,
                cliente.value,
                from_app,
                respuesta.status_code,
            )
            raise AppleSignInError(f"Apple {que} failed")
        return respuesta
