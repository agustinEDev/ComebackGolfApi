"""
Los avisos a iOS por APNs, directamente y por HTTP/2 (ADR-063).

- El host es fijo en el código (producción o sandbox, según el entorno del token): nada
  que llegue de fuera elige a dónde se conecta.
- El JWT del proveedor (ES256, `kid` = APNS_KEY_ID, `iss` = APPLE_TEAM_ID) se firma con
  la .p8 propia de APNs y se reutiliza 50 minutos (Apple pide renovarlo entre 20 y 60).
- Alerta: `aps.alert`, `aps.badge` y `aps.sound`, prioridad 10. Solo el número:
  `aps.badge`, prioridad 5 y `apns-collapse-id`, con el tipo `alert` (Apple reserva
  `background` para los avisos con `content-available`, sin número).
- 410, o 400 con BadDeviceToken / DeviceTokenNotForTopic / Unregistered: el dispositivo
  ya no vale. Un JWT caducado o rechazado se firma de nuevo en el siguiente. El resto,
  un fallo (se reintenta).

Nunca se escribe en el log el token del dispositivo ni el texto del aviso.
"""

import logging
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
from src.modules.user.domain.value_objects.push_token import (
    ApnsEnvironment,
    PushPlatform,
    PushToken,
)

logger = logging.getLogger(__name__)

HOSTS = {
    ApnsEnvironment.PRODUCTION: "https://api.push.apple.com",
    ApnsEnvironment.SANDBOX: "https://api.sandbox.push.apple.com",
}
VIDA_DEL_JWT_S = 50 * 60
TIEMPO_LIMITE = httpx.Timeout(10.0, connect=5.0)
# Lo que dice Apple de un dispositivo que ya no recibe avisos de esta app
RAZONES_DE_DISPOSITIVO_INVALIDO = frozenset(
    {"BadDeviceToken", "DeviceTokenNotForTopic", "Unregistered"}
)
RAZONES_DEL_JWT = frozenset({"ExpiredProviderToken", "InvalidProviderToken"})
# Apple no deja firmar otro más a menudo (TooManyProviderTokenUpdates)
MINIMO_ENTRE_FIRMAS_S = 20 * 60
RUTA_DEL_DISPOSITIVO = "/3/device/"


class _SinElDispositivo(logging.Filter):
    """
    httpx escribe en su log cada URL que pide (INFO), y la de APNs lleva el token del
    dispositivo: se tapa antes de que salga (caso 13 de la tabla). El resto, tal cual.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and any(
            RUTA_DEL_DISPOSITIVO in str(a) for a in record.args
        ):
            record.args = tuple(
                str(a).split(RUTA_DEL_DISPOSITIVO)[0] + RUTA_DEL_DISPOSITIVO + "***"
                if RUTA_DEL_DISPOSITIVO in str(a)
                else a
                for a in record.args
            )
        return True


_FILTRO = _SinElDispositivo()
if _FILTRO not in logging.getLogger("httpx").filters:
    logging.getLogger("httpx").addFilter(_FILTRO)
# h2 y hpack escriben en DEBUG las cabeceras de cada petición: la ruta con el token del
# dispositivo y el JWT del proveedor. Nunca por debajo de WARNING
for _nombre in ("h2", "hpack"):
    logging.getLogger(_nombre).setLevel(logging.WARNING)


class ApnsPushSender:
    """El envío a un iPhone."""

    def __init__(
        self,
        key_id: str,
        private_key: str,
        team_id: str,
        bundle_id: str,
        cliente: httpx.AsyncClient | None = None,
        reloj: Callable[[], float] = time.time,
    ):
        self._key_id = key_id
        self._private_key = private_key
        self._team_id = team_id
        self._bundle_id = bundle_id
        self._cliente = cliente
        self._reloj = reloj
        self._jwt: tuple[str, float] | None = None

    def acepta(self, plataforma: PushPlatform) -> bool:
        return plataforma is PushPlatform.IOS

    def _firma(self) -> str:
        """El JWT del proveedor, el mismo durante 50 minutos."""
        ahora = self._reloj()
        if self._jwt is not None and ahora - self._jwt[1] < VIDA_DEL_JWT_S:
            return self._jwt[0]
        firmado = jwt.encode(
            {"iss": self._team_id, "iat": int(ahora)},
            self._private_key,
            algorithm="ES256",
            headers={"kid": self._key_id},
        )
        self._jwt = (firmado, ahora)
        return firmado

    def _http(self) -> httpx.AsyncClient:
        """Una conexión HTTP/2 para todo el proceso (Apple pide reutilizarla)."""
        if self._cliente is None:
            # Sin variables de entorno (proxies, certificados): solo los hosts fijos
            self._cliente = httpx.AsyncClient(
                http2=True, timeout=TIEMPO_LIMITE, follow_redirects=False, trust_env=False
            )
        return self._cliente

    async def cierra(self) -> None:
        if self._cliente is not None:
            await self._cliente.aclose()
            self._cliente = None

    @staticmethod
    def _cuerpo(mensaje: MensajePush) -> dict[str, Any]:
        if not mensaje.es_alerta:
            return {"aps": {"badge": mensaje.numero}}
        cuerpo: dict[str, Any] = {
            "aps": {
                "alert": {"body": mensaje.cuerpo},
                "badge": mensaje.numero,
                "sound": "default",
            }
        }
        if mensaje.ruta:
            cuerpo["route"] = mensaje.ruta
        return cuerpo

    async def envia(self, token: PushToken, mensaje: MensajePush) -> Entrega:
        if token.platform is not PushPlatform.IOS:
            return Entrega(ResultadoDelEnvio.FAILED)
        host = HOSTS[token.apns_environment or ApnsEnvironment.PRODUCTION]
        cabeceras = {
            "authorization": f"bearer {self._firma()}",
            "apns-topic": self._bundle_id,
            "apns-push-type": "alert",
            "apns-priority": "10" if mensaje.es_alerta else "5",
        }
        if not mensaje.es_alerta:
            cabeceras["apns-collapse-id"] = "badge"
        # La alerta, hasta que caduca (12 h); el número, solo ahora: el siguiente lo pondrá
        cabeceras["apns-expiration"] = (
            str(int(mensaje.caduca.replace(tzinfo=UTC).timestamp()))
            if mensaje.es_alerta and mensaje.caduca
            else "0"
        )
        inicio = datetime.fromtimestamp(self._reloj(), tz=UTC).replace(tzinfo=None)
        try:
            respuesta = await self._http().post(
                f"{host}{RUTA_DEL_DISPOSITIVO}{token.value}",
                json=self._cuerpo(mensaje),
                headers=cabeceras,
            )
        except httpx.HTTPError as error:
            logger.warning("APNs call failed: %s", type(error).__name__)
            return Entrega(ResultadoDelEnvio.FAILED)
        return self._resultado(respuesta, inicio)

    def _resultado(self, respuesta: httpx.Response, inicio: datetime) -> Entrega:
        if respuesta.status_code == httpx.codes.OK:
            return Entrega(ResultadoDelEnvio.SENT)
        razon = _razon(respuesta)
        if respuesta.status_code == httpx.codes.GONE or (
            respuesta.status_code == httpx.codes.BAD_REQUEST
            and razon in RAZONES_DE_DISPOSITIVO_INVALIDO
        ):
            # Desde cuándo (el `timestamp` de un 410; si no lo dice, desde que se mandó):
            # un token guardado después vale
            return Entrega(ResultadoDelEnvio.INVALID_DEVICE, _desde(respuesta) or inicio)
        if (
            razon in RAZONES_DEL_JWT
            and self._jwt is not None
            and self._reloj() - self._jwt[1] >= MINIMO_ENTRE_FIRMAS_S
        ):
            # Se firma otro en el siguiente envío, no más de uno cada 20 minutos
            self._jwt = None
        logger.warning("APNs refused a push: %s %s", respuesta.status_code, razon)
        return Entrega(ResultadoDelEnvio.FAILED)


def _razon(respuesta: httpx.Response) -> str:
    """El `reason` de Apple, solo si es una palabra conocida (para el log)."""
    try:
        cuerpo = respuesta.json()
    except ValueError:
        return ""
    # Un cuerpo que no es un objeto (una lista, un número) no dice ninguna razón
    razon = cuerpo.get("reason", "") if isinstance(cuerpo, dict) else ""
    return razon if isinstance(razon, str) and razon.isalnum() else ""


def _desde(respuesta: httpx.Response) -> datetime | None:
    """El `timestamp` de un 410 de Apple (milisegundos), en UTC y sin zona; si no, None."""
    try:
        milisegundos = respuesta.json().get("timestamp")
    except (ValueError, AttributeError):
        return None
    if not isinstance(milisegundos, int) or isinstance(milisegundos, bool) or milisegundos <= 0:
        return None
    try:
        return datetime.fromtimestamp(milisegundos / 1000, tz=UTC).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return None
