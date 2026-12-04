"""
La configuración de los avisos al móvil (ADR-063): si están encendidos y por dónde, y qué
se comprueba al arrancar fuera de desarrollo (como «Iniciar sesión con Apple»).

- APNs (iOS): `APNS_KEY_ID`, `APNS_PRIVATE_KEY` (una .p8 EC P-256, solo para APNs),
  `APPLE_TEAM_ID` (firma el JWT del proveedor) y `APPLE_BUNDLE_ID` (el topic). Sin
  `APNS_KEY_ID` ni `APNS_PRIVATE_KEY` no hay APNs: las dos de Apple pueden estar puestas
  por «Iniciar sesión con Apple». Con alguna de las de APNs, todas y bien escritas.
- FCM (Android): `FCM_SERVICE_ACCOUNT_JSON`, el JSON de una cuenta de servicio.

Sin ninguno, las rutas de los tokens responden 404, como si no existieran; con uno solo,
solo se aceptan los tokens de su plataforma. Fuera de desarrollo, una configuración a
medias o mal escrita no arranca; en desarrollo, ese proveedor queda apagado con un aviso en
el log. Los mensajes nombran la variable, nunca su valor, y el `repr` no enseña secretos.
"""

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field

from src.config.configuracion_de_apple import (
    DNS_INVERSO,
    ID_DE_APPLE,
    es_una_clave_p256,
    normaliza_la_clave_privada,
)
from src.modules.user.domain.value_objects.push_token import PushPlatform

logger = logging.getLogger(__name__)

# Las que encienden APNs (las otras dos pueden ser de «Iniciar sesión con Apple»)
VARIABLES_PROPIAS_DE_APNS = ("APNS_KEY_ID", "APNS_PRIVATE_KEY")
VARIABLES_DE_APNS = (*VARIABLES_PROPIAS_DE_APNS, "APPLE_TEAM_ID", "APPLE_BUNDLE_ID")
VARIABLE_DE_FCM = "FCM_SERVICE_ACCOUNT_JSON"
# Lo que necesita una cuenta de servicio para pedir el token de FCM HTTP v1
CAMPOS_DE_LA_CUENTA_DE_SERVICIO = ("type", "project_id", "private_key", "client_email")


def _valor(entorno: Mapping[str, str], nombre: str) -> str:
    return (entorno.get(nombre) or "").strip()


def _comprueba_apns(entorno: Mapping[str, str]) -> bool:
    """
    False sin APNs; True con todo bien.

    Raises:
        RuntimeError: a medias o mal escrito, con la variable y nunca su valor
    """
    if not any(_valor(entorno, v) for v in VARIABLES_PROPIAS_DE_APNS):
        return False
    faltan = [v for v in VARIABLES_DE_APNS if not _valor(entorno, v)]
    if faltan:
        raise RuntimeError(f"APNs configurado a medias: faltan {', '.join(faltan)}; no se arranca")
    for nombre in ("APNS_KEY_ID", "APPLE_TEAM_ID"):
        if not ID_DE_APPLE.match(_valor(entorno, nombre)):
            raise RuntimeError(f"{nombre} no son 10 letras mayúsculas o cifras; no se arranca")
    if not DNS_INVERSO.match(_valor(entorno, "APPLE_BUNDLE_ID")):
        raise RuntimeError(
            "APPLE_BUNDLE_ID no es un identificador como com.ejemplo.app; no se arranca"
        )
    clave = normaliza_la_clave_privada(entorno["APNS_PRIVATE_KEY"])
    if not es_una_clave_p256(clave):
        raise RuntimeError("APNS_PRIVATE_KEY no es una clave .p8 (EC P-256); no se arranca")
    # Una clave solo para APNs (ADR-063): revocar la de «Iniciar sesión con Apple» no puede
    # dejar sin avisos, ni al revés
    if _valor(entorno, "APNS_KEY_ID") == _valor(entorno, "APPLE_KEY_ID"):
        raise RuntimeError("APNS_KEY_ID es la de APPLE_KEY_ID: APNs lleva la suya; no se arranca")
    if clave == normaliza_la_clave_privada(entorno.get("APPLE_PRIVATE_KEY")):
        raise RuntimeError(
            "APNS_PRIVATE_KEY es la de APPLE_PRIVATE_KEY: APNs lleva la suya; no se arranca"
        )
    return True


def _comprueba_fcm(entorno: Mapping[str, str]) -> bool:
    """
    False sin FCM; True con una cuenta de servicio.

    Raises:
        RuntimeError: si no es una cuenta de servicio, nunca con su contenido
    """
    crudo = _valor(entorno, VARIABLE_DE_FCM)
    if not crudo:
        return False
    try:
        cuenta = json.loads(crudo)
    except ValueError:
        raise RuntimeError(f"{VARIABLE_DE_FCM} no es JSON; no se arranca") from None
    if (
        not isinstance(cuenta, dict)
        or cuenta.get("type") != "service_account"
        or not all(
            isinstance(cuenta.get(campo), str) and cuenta[campo].strip()
            for campo in CAMPOS_DE_LA_CUENTA_DE_SERVICIO
        )
    ):
        raise RuntimeError(
            f"{VARIABLE_DE_FCM} no es una cuenta de servicio (type, project_id, private_key,"
            " client_email); no se arranca"
        )
    if not _es_una_clave_rsa(cuenta["private_key"]):
        raise RuntimeError(
            f"{VARIABLE_DE_FCM} lleva una private_key que no es una clave RSA PKCS#8; no se arranca"
        )
    return True


def _es_una_clave_rsa(pem: str) -> bool:
    """Si es una clave privada RSA que se puede leer (la de una cuenta de servicio)."""
    # Solo aquí, al arrancar: el resto de config no carga cryptography
    from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: PLC0415
    from cryptography.hazmat.primitives.serialization import (  # noqa: PLC0415
        load_pem_private_key,
    )

    try:
        clave = load_pem_private_key(pem.encode(), password=None)
    except (ValueError, TypeError):
        return False
    return isinstance(clave, rsa.RSAPrivateKey)


def comprueba_la_configuracion_de_push(entorno: Mapping[str, str]) -> None:
    """
    Fuera de desarrollo: cada proveedor, o sin configurar, o completo y bien escrito.

    Raises:
        RuntimeError: con la variable que falla, nunca su valor
    """
    _comprueba_apns(entorno)
    _comprueba_fcm(entorno)


def _utilizable(nombre: str, comprueba, entorno: Mapping[str, str]) -> bool:
    """Si el proveedor se puede usar; mal escrito (solo en desarrollo llega aquí), apagado."""
    try:
        return bool(comprueba(entorno))
    except RuntimeError as error:
        # El mensaje nombra la variable, nunca su valor
        logger.warning("Push notifications through %s disabled: %s", nombre, error)
        return False


@dataclass(frozen=True)
class ConfiguracionDePush:
    """Las variables de los avisos, ya leídas y comprobadas."""

    apns: bool = False
    fcm: bool = False
    apns_key_id: str = ""
    apns_private_key: str = field(default="", repr=False)
    apple_team_id: str = ""
    apple_bundle_id: str = ""
    fcm_service_account_json: str = field(default="", repr=False)

    @classmethod
    def desde(cls, entorno: Mapping[str, str]) -> "ConfiguracionDePush":
        """Desde el entorno (o cualquier diccionario, en los tests)."""
        apns = _utilizable("APNs", _comprueba_apns, entorno)
        fcm = _utilizable("FCM", _comprueba_fcm, entorno)
        return cls(
            apns=apns,
            fcm=fcm,
            apns_key_id=_valor(entorno, "APNS_KEY_ID") if apns else "",
            apns_private_key=normaliza_la_clave_privada(entorno.get("APNS_PRIVATE_KEY"))
            if apns
            else "",
            apple_team_id=_valor(entorno, "APPLE_TEAM_ID") if apns else "",
            apple_bundle_id=_valor(entorno, "APPLE_BUNDLE_ID") if apns else "",
            fcm_service_account_json=_valor(entorno, VARIABLE_DE_FCM) if fcm else "",
        )

    @property
    def activado(self) -> bool:
        """Si los avisos están encendidos: con APNs o con FCM."""
        return self.apns or self.fcm

    @property
    def plataformas(self) -> frozenset[PushPlatform]:
        """Las plataformas cuyos tokens se aceptan: las que tienen su proveedor."""
        return frozenset(
            plataforma
            for plataforma, puede in (
                (PushPlatform.IOS, self.apns),
                (PushPlatform.ANDROID, self.fcm),
            )
            if puede
        )
