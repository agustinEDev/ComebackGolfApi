"""
Los avisos a Android por FCM HTTP v1 (ADR-063).

- Los hosts son fijos en el código: el de FCM y el de los tokens de acceso de Google. El
  `token_uri` del JSON de la cuenta de servicio no se usa, y el `project_id`, que va en
  la ruta, tiene que ser un identificador de proyecto de Google.
- El token de acceso sale de un JWT RS256 firmado con la clave de la cuenta de servicio
  (scope de Firebase Messaging) y se reutiliza hasta un minuto antes de caducar.
- Alerta: `notification` con su texto y `android.notification.notification_count`, con la
  ruta en `data`. Solo el número: un mensaje de datos.
- UNREGISTERED, o INVALID_ARGUMENT por el token del mensaje: el dispositivo ya no vale.
  Un 401 pide otro token de acceso en el siguiente. El resto, un fallo (se reintenta).

Nunca se escribe en el log el token del dispositivo, el de acceso ni el texto del aviso.
"""

import json
import logging
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import jwt

from src.modules.user.application.ports.push_sender_port import (
    Entrega,
    MensajePush,
    ResultadoDelEnvio,
)
from src.modules.user.domain.value_objects.push_token import PushPlatform, PushToken

logger = logging.getLogger(__name__)

FCM_HOST = "https://fcm.googleapis.com"
OAUTH_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
TIEMPO_LIMITE = httpx.Timeout(10.0, connect=5.0)
MARGEN_DE_CADUCIDAD_S = 60
VIDA_DE_UNA_ALERTA_S = 12 * 60 * 60
# Un identificador de proyecto de Google: minúsculas, cifras y guiones, de 6 a 30
PROYECTO = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")


class FcmConfiguracionInvalidaError(ValueError):
    """La cuenta de servicio no sirve (nunca con su contenido)."""


class FcmPushSender:
    """El envío a un Android."""

    def __init__(
        self,
        cuenta_de_servicio_json: str,
        cliente: httpx.AsyncClient | None = None,
        reloj: Callable[[], float] = time.time,
    ):
        try:
            cuenta = json.loads(cuenta_de_servicio_json)
            self._proyecto = str(cuenta["project_id"])
            self._email = str(cuenta["client_email"])
            self._clave = str(cuenta["private_key"])
        except (ValueError, KeyError, TypeError):
            raise FcmConfiguracionInvalidaError("FCM service account is not valid") from None
        if not PROYECTO.fullmatch(self._proyecto):
            raise FcmConfiguracionInvalidaError("FCM project_id is not a Google project id")
        self._cliente = cliente
        self._reloj = reloj
        self._acceso: tuple[str, float] | None = None
        self._avisado_de_la_credencial = False

    def acepta(self, plataforma: PushPlatform) -> bool:
        return plataforma is PushPlatform.ANDROID

    def _http(self) -> httpx.AsyncClient:
        if self._cliente is None:
            # Sin variables de entorno (proxies, certificados): solo los hosts fijos
            self._cliente = httpx.AsyncClient(
                timeout=TIEMPO_LIMITE, follow_redirects=False, trust_env=False
            )
        return self._cliente

    async def cierra(self) -> None:
        if self._cliente is not None:
            await self._cliente.aclose()
            self._cliente = None

    async def _de_acceso(self) -> str | None:
        """El token de acceso de Google, reutilizado hasta un minuto antes de caducar."""
        ahora = self._reloj()
        if self._acceso is not None and ahora < self._acceso[1]:
            return self._acceso[0]
        afirmacion = jwt.encode(
            {
                "iss": self._email,
                "scope": SCOPE,
                "aud": OAUTH_URL,
                "iat": int(ahora),
                "exp": int(ahora) + 3600,
            },
            self._clave,
            algorithm="RS256",
        )
        try:
            respuesta = await self._http().post(
                OAUTH_URL,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": afirmacion,
                },
            )
            datos = respuesta.json()
        except (httpx.HTTPError, ValueError) as error:
            logger.warning("Google OAuth call failed: %s", type(error).__name__)
            return None
        acceso = datos.get("access_token") if isinstance(datos, dict) else None
        if respuesta.status_code != httpx.codes.OK or not isinstance(acceso, str):
            logger.warning("Google OAuth refused the service account: %s", respuesta.status_code)
            return None
        vida = datos.get("expires_in", 3600)
        vida = vida if isinstance(vida, int) else 3600
        self._acceso = (acceso, ahora + vida - MARGEN_DE_CADUCIDAD_S)
        return acceso

    def _mensaje(self, token: PushToken, mensaje: MensajePush) -> dict[str, Any]:
        if not mensaje.es_alerta:
            # El número, solo ahora: el siguiente lo pondrá
            return {
                "token": token.value,
                "data": {"badge": str(mensaje.numero)},
                "android": {"priority": "NORMAL", "ttl": "0s"},
            }
        datos = {"badge": str(mensaje.numero)}
        if mensaje.ruta:
            datos["route"] = mensaje.ruta
        return {
            "token": token.value,
            "notification": {"body": mensaje.cuerpo},
            "data": datos,
            "android": {
                "priority": "HIGH",
                "ttl": self._vida(mensaje),
                "notification": {"notification_count": mensaje.numero, "sound": "default"},
            },
        }

    async def envia(self, token: PushToken, mensaje: MensajePush) -> Entrega:
        if token.platform is not PushPlatform.ANDROID:
            return Entrega(ResultadoDelEnvio.FAILED)
        acceso = await self._de_acceso()
        if acceso is None:
            return Entrega(ResultadoDelEnvio.FAILED)
        inicio = datetime.fromtimestamp(self._reloj(), tz=UTC).replace(tzinfo=None)
        try:
            respuesta = await self._http().post(
                f"{FCM_HOST}/v1/projects/{self._proyecto}/messages:send",
                json={"message": self._mensaje(token, mensaje)},
                headers={"authorization": f"Bearer {acceso}"},
            )
        except httpx.HTTPError as error:
            logger.warning("FCM call failed: %s", type(error).__name__)
            return Entrega(ResultadoDelEnvio.FAILED)
        resultado = self._resultado(respuesta)
        # Sin fecha de Google: desde que se mandó (un token guardado después vale)
        return Entrega(resultado, inicio if resultado is ResultadoDelEnvio.INVALID_DEVICE else None)

    def _vida(self, mensaje: MensajePush) -> str:
        """Lo que FCM la guarda si el teléfono no está: hasta que caduca (12 h como mucho)."""
        if mensaje.caduca is None:
            return f"{VIDA_DE_UNA_ALERTA_S}s"
        ahora = datetime.fromtimestamp(self._reloj(), tz=UTC).replace(tzinfo=None)
        segundos = int((mensaje.caduca - ahora).total_seconds())
        return f"{min(max(segundos, 0), VIDA_DE_UNA_ALERTA_S)}s"

    def _resultado(self, respuesta: httpx.Response) -> ResultadoDelEnvio:
        if respuesta.status_code == httpx.codes.OK:
            return ResultadoDelEnvio.SENT
        codigos, campos = _detalles(respuesta)
        # SENDER_ID_MISMATCH: el token es de otro proyecto de Firebase; nunca valdrá aquí
        if codigos & {"UNREGISTERED", "SENDER_ID_MISMATCH"} or (
            "INVALID_ARGUMENT" in codigos and "message.token" in campos
        ):
            return ResultadoDelEnvio.INVALID_DEVICE
        if "THIRD_PARTY_AUTH_ERROR" in codigos and not self._avisado_de_la_credencial:
            # Las credenciales de APNs en Firebase (o las de la web): no es cosa del
            # dispositivo. Un error una vez por proceso, y el aviso se reintenta como fallo
            self._avisado_de_la_credencial = True
            logger.error("FCM rejected the provider setup: THIRD_PARTY_AUTH_ERROR")
        if respuesta.status_code == httpx.codes.UNAUTHORIZED:
            # Se pide otro token de acceso en el siguiente envío
            self._acceso = None
        logger.warning("FCM refused a push: %s %s", respuesta.status_code, sorted(codigos))
        return ResultadoDelEnvio.FAILED


def _detalles(respuesta: httpx.Response) -> tuple[set[str], set[str]]:
    """Los `errorCode` (y el `status`) del error de FCM, y los campos que señala."""
    try:
        error = respuesta.json().get("error", {})
    except (ValueError, AttributeError):
        return set(), set()
    if not isinstance(error, dict):
        return set(), set()
    codigos: set[str] = set()
    campos: set[str] = set()
    if isinstance(error.get("status"), str):
        codigos.add(error["status"])
    for detalle in error.get("details") or []:
        if not isinstance(detalle, dict):
            continue
        if isinstance(detalle.get("errorCode"), str):
            codigos.add(detalle["errorCode"])
        for violacion in detalle.get("fieldViolations") or []:
            if isinstance(violacion, dict) and isinstance(violacion.get("field"), str):
                campos.add(violacion["field"])
    # Solo palabras conocidas al log
    return {c for c in codigos if c.replace("_", "").isalnum()}, campos
