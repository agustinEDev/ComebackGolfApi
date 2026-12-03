"""
El lector de los avisos de servidor a servidor de Apple (ADR-062).

El aviso es un JWT firmado por Apple con las claves de su JWKS (las mismas que los
id_token; guardadas 24 horas y pedidas otra vez, una vez, ante un `kid` desconocido):

- Solo RS256; emisor `https://appleid.apple.com`; audiencia el client id de la app. Apple
  los manda al App ID principal (el bundle id); se acepta también el Services ID, que es
  nuestro, por si los manda con él (no está claro en su documentación).
- `iat` obligatorio y no futuro, y `exp` si lo trae, con 60 s de margen.
- `events`: un JSON en texto (o ya un objeto) con `type` (`account-delete` o
  `account-deleted`, que Apple escribe de las dos maneras, son el mismo), `sub` y `event_time` (segundos
  desde 1970; si parece en milisegundos, se pasa a segundos). Sin un `event_time` válido,
  cuenta el `iat` del aviso: siempre hay una hora con la que decidir qué llega tarde.
- Las claves: el MISMO cliente del JWKS que el inicio de sesión (uno por proceso, 24 horas),
  que solo vuelve a pedirlas ante un `kid` desconocido una vez cada 5 minutos: un aviso
  inventado no hace que la API llame a Apple cada vez. Lo que es pasajero (no se pudieron
  pedir las claves, la respuesta no se lee, o el `kid` no está y aún no se pueden volver a
  pedir) es AvisoDeAppleNoComprobableError (503: Apple lo reenvía), cada caso con su línea
  en el log; firma o claims malas, 400. Un `kid` inventado también da 503: no hace nada.

Nunca va al log el aviso, el `sub` ni el correo.
"""

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any

import jwt

from src.modules.user.application.ports.notificaciones_de_apple_port import (
    AvisoDeApple,
    AvisoDeAppleInvalidoError,
    AvisoDeAppleNoComprobableError,
    ILectorDeAvisosDeApple,
    TipoDeAvisoDeApple,
)
from src.modules.user.infrastructure.external.apple_sign_in_service import (
    APPLE_ISSUER,
    MARGEN_DEL_RELOJ,
)

logger = logging.getLogger(__name__)

# Un `event_time` por encima de esto no son segundos (año 5138): son milisegundos
_COMO_MUCHO_EN_SEGUNDOS = 10**11
_MILISEGUNDOS = 1000
_TOPE_DEL_SUB = 255
_TOPE_DE_EVENTS = 4096
# El tipo de cada evento: los nuestros, y `account-deleted`, como lo escribe a veces la
# documentación de Apple, que es el mismo `account-delete`. Uno que no está aquí, None
_TIPOS = {
    **{tipo.value: tipo for tipo in TipoDeAvisoDeApple},
    "account-deleted": TipoDeAvisoDeApple.CUENTA_BORRADA,
}
# Cómo dice PyJWT que el `kid` no está en las claves (tras volver a pedirlas, si podía)
_NO_ESTA_EL_KID = "Unable to find a signing key that matches"


class LectorDeAvisosDeApple(ILectorDeAvisosDeApple):
    """El adaptador con PyJWT y el JWKS de Apple."""

    def __init__(self, audiencias: tuple[str, ...], *, claves: jwt.PyJWKClient):
        """
        Args:
            audiencias: Los client id que valen como `aud` (el bundle id y el Services ID)
            claves: El cliente del JWKS de Apple: el del proceso, el mismo del inicio de
                sesión (get_claves_de_apple); los tests ponen uno propio
        """
        if not audiencias or not all(audiencias):
            raise ValueError("At least one Apple client id is required")
        self._audiencias = list(audiencias)
        self._claves = claves

    async def lee(self, payload: str) -> AvisoDeApple:
        claims = await self._claims(payload)
        return _el_aviso(claims.get("events"), emitido=_cuando(claims.get("iat")))

    async def _claims(self, payload: str) -> dict[str, Any]:
        clave = await self._clave_de(payload)
        try:
            return jwt.decode(
                payload,
                clave.key,
                algorithms=["RS256"],
                audience=self._audiencias,
                issuer=APPLE_ISSUER,
                leeway=MARGEN_DEL_RELOJ,
                options={"require": ["iss", "aud", "iat", "events"]},
            )
        except jwt.PyJWTError as error:
            # El tipo dice qué falló; nunca el aviso
            logger.warning("Apple notification rejected: %s", type(error).__name__)
            raise AvisoDeAppleInvalidoError("Invalid Apple notification") from None

    async def _clave_de(self, payload: str) -> jwt.PyJWK:
        """
        La clave de Apple del `kid` del aviso.

        Raises:
            AvisoDeAppleInvalidoError: Un aviso que no es un JWT, o sin `kid` (400)
            AvisoDeAppleNoComprobableError: Las claves no se pudieron pedir (red, tiempo de
                espera, respuesta rota), o el `kid` no está y no se pueden volver a pedir
                todavía (la espera de 5 minutos): Apple lo reenvía más tarde (503)
        """
        try:
            kid = jwt.get_unverified_header(payload).get("kid")
        except jwt.PyJWTError as error:
            logger.warning("Apple notification rejected: %s", type(error).__name__)
            raise AvisoDeAppleInvalidoError("Invalid Apple notification") from None
        if not isinstance(kid, str) or not kid:
            raise _invalido("no key id")
        try:
            return await asyncio.to_thread(self._claves.get_signing_key, kid)
        except jwt.PyJWKClientConnectionError as error:
            logger.warning("Apple keys could not be fetched: %s", type(error).__name__)
        except (jwt.PyJWKClientError, jwt.PyJWKSetError) as error:
            if _NO_ESTA_EL_KID in str(error):
                # Su propia línea, sin nada del aviso: el `kid` no está en las claves, y no
                # se pueden volver a pedir todavía (o ya se pidieron y tampoco está)
                logger.warning("Apple notification with an unknown key id")
            else:
                logger.warning("Apple keys unusable: %s", type(error).__name__)
        except ValueError as error:
            # Una respuesta que no es JSON, o cortada (json.JSONDecodeError)
            logger.warning("Apple keys unreadable: %s", type(error).__name__)
        raise AvisoDeAppleNoComprobableError("Apple keys unavailable")


def _el_aviso(events: object, *, emitido: datetime | None) -> AvisoDeApple:
    """El aviso de la claim `events`, o AvisoDeAppleInvalidoError si no tiene su forma."""
    if isinstance(events, str):
        if len(events) > _TOPE_DE_EVENTS:
            raise _invalido("events too long")
        try:
            events = json.loads(events)
        except ValueError:
            raise _invalido("events is not JSON") from None
    if not isinstance(events, dict):
        raise _invalido("events is not an object")
    sub = events.get("sub")
    if not isinstance(sub, str) or not sub.strip() or len(sub) > _TOPE_DEL_SUB:
        raise _invalido("events without a subject")
    tipo = events.get("type")
    if not isinstance(tipo, str):
        raise _invalido("events without a type")
    ocurrio = _cuando(events.get("event_time")) or emitido
    if ocurrio is None:
        raise _invalido("no event time")
    return AvisoDeApple(
        tipo=_TIPOS.get(tipo),
        subject=sub,
        ocurrio=ocurrio,
    )


def _cuando(valor: object) -> datetime | None:
    """`event_time` en UTC sin zona; None si no lo trae o no es un número válido."""
    if isinstance(valor, bool) or not isinstance(valor, int | float) or valor <= 0:
        return None
    segundos = valor / _MILISEGUNDOS if valor > _COMO_MUCHO_EN_SEGUNDOS else valor
    try:
        return datetime.fromtimestamp(segundos, UTC).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return None


def _invalido(motivo: str) -> AvisoDeAppleInvalidoError:
    logger.warning("Apple notification rejected: %s", motivo)
    return AvisoDeAppleInvalidoError("Invalid Apple notification")
