"""
La configuración de «Iniciar sesión con Apple» (ADR-060): qué variables hay, cuándo está
activado y qué se comprueba al arrancar fuera de desarrollo.

Apple está activado solo con TODAS las variables puestas. Fuera de desarrollo, con
alguna puesta y otra no, la app no arranca (una configuración a medias se veía como un
botón que siempre falla); y con todas, cada una tiene que tener su forma. Los mensajes
dicen qué variable falla, nunca su valor: la clave privada y la de cifrado son secretos.
"""

import base64
import binascii
import logging
import re
from collections.abc import Mapping
from functools import lru_cache
from urllib.parse import urlsplit

from src.config.arranque_seguro import en_lista

logger = logging.getLogger(__name__)

VARIABLES_DE_APPLE = (
    "APPLE_TEAM_ID",
    "APPLE_KEY_ID",
    "APPLE_PRIVATE_KEY",
    "APPLE_SERVICES_ID",
    "APPLE_BUNDLE_ID",
    "APPLE_REDIRECT_URI",
    "APPLE_TOKEN_KEY",
)

# La ruta a la que vuelve Apple en la API (la de la app de Android sale de esta)
RUTA_DE_VUELTA = "/api/v1/auth/apple/callback"
RUTA_DE_VUELTA_DE_LA_APP = "/api/v1/auth/apple/app-callback"

LONGITUD_DE_LA_CLAVE_DE_CIFRADO = 32  # bytes: AES-256

# El Team ID y el Key ID de Apple: 10 letras mayúsculas o cifras
_ID_DE_APPLE = re.compile(r"^[A-Z0-9]{10}$")
# Un identificador en DNS inverso (com.comebackgolf.app)
_DNS_INVERSO = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")


def normaliza_la_clave_privada(pem: str | None) -> str:
    """
    La clave .p8 tal como la quiere `cryptography`.

    En el panel de Render (y en un .env de una línea) llega con `\\n` literales en vez
    de saltos de línea, o entre comillas: se arregla aquí, una vez.
    """
    texto = (pem or "").strip().strip('"').strip("'").replace("\\n", "\n").strip()
    return f"{texto}\n" if texto else ""


def apple_configurado(entorno: Mapping[str, str]) -> bool:
    """Si están TODAS las variables de Apple (con algo que no sean espacios)."""
    return all((entorno.get(v) or "").strip() for v in VARIABLES_DE_APPLE)


def claves_de_cifrado(valor: str | None) -> list[bytes]:
    """
    Las claves de APPLE_TOKEN_KEY: base64 de 32 bytes, separadas por comas.

    La primera cifra; todas descifran. Para rotarla se pone la nueva delante y se deja
    la vieja detrás hasta que no quede nada cifrado con ella.

    Raises:
        ValueError: Una entrada no es base64 o no da 32 bytes (sin decir cuál vale)
    """
    claves: list[bytes] = []
    for trozo in en_lista(valor):
        try:
            clave = base64.b64decode(trozo, validate=True)
        except (binascii.Error, ValueError) as error:
            raise ValueError("APPLE_TOKEN_KEY entry is not base64") from error
        if len(clave) != LONGITUD_DE_LA_CLAVE_DE_CIFRADO:
            raise ValueError("APPLE_TOKEN_KEY entry is not 32 bytes")
        claves.append(clave)
    return claves


def _es_una_vuelta_de_apple(url: str) -> bool:
    """https, con host, sin credenciales, puerto raro, consulta ni fragmento, y la ruta fija."""
    if any(c.isspace() for c in url) or "?" in url or "#" in url:
        return False
    try:
        partes = urlsplit(url)
        puerto = partes.port
    except ValueError:
        return False
    return (
        partes.scheme == "https"
        and bool(partes.hostname)
        and partes.username is None
        and partes.password is None
        and puerto in (None, 443)
        and partes.path == RUTA_DE_VUELTA
    )


def _es_una_clave_p256(pem: str) -> bool:
    """Si es una clave privada EC P-256 (la .p8 de Apple), sin decir nada de ella."""
    # Solo aquí, al arrancar: el resto de config no carga cryptography
    from cryptography.hazmat.primitives.asymmetric import ec  # noqa: PLC0415
    from cryptography.hazmat.primitives.serialization import (  # noqa: PLC0415
        load_pem_private_key,
    )

    try:
        clave = load_pem_private_key(pem.encode(), password=None)
    except (ValueError, TypeError):
        return False
    return isinstance(clave, ec.EllipticCurvePrivateKey) and isinstance(clave.curve, ec.SECP256R1)


def comprueba_la_configuracion_de_apple(entorno: Mapping[str, str]) -> None:
    """
    Fuera de desarrollo: o ninguna variable de Apple, o todas y bien escritas.

    Raises:
        RuntimeError: Con la variable que falla, nunca su valor
    """
    puestas = [v for v in VARIABLES_DE_APPLE if (entorno.get(v) or "").strip()]
    if not puestas:
        return
    if len(puestas) != len(VARIABLES_DE_APPLE):
        faltan = ", ".join(v for v in VARIABLES_DE_APPLE if v not in puestas)
        raise RuntimeError(f"Apple configurado a medias: faltan {faltan}; no se arranca")
    for nombre in ("APPLE_TEAM_ID", "APPLE_KEY_ID"):
        if not _ID_DE_APPLE.match(entorno[nombre].strip()):
            raise RuntimeError(f"{nombre} no son 10 letras mayúsculas o cifras; no se arranca")
    for nombre in ("APPLE_SERVICES_ID", "APPLE_BUNDLE_ID"):
        if not _DNS_INVERSO.match(entorno[nombre].strip()):
            raise RuntimeError(
                f"{nombre} no es un identificador como com.ejemplo.app; no se arranca"
            )
    if entorno["APPLE_SERVICES_ID"].strip() == entorno["APPLE_BUNDLE_ID"].strip():
        raise RuntimeError("APPLE_SERVICES_ID y APPLE_BUNDLE_ID son el mismo; no se arranca")
    vueltas = en_lista(entorno["APPLE_REDIRECT_URI"])
    # Con solo comas, `all` de nada sería True: hace falta al menos una
    if not vueltas or not all(_es_una_vuelta_de_apple(u) for u in vueltas):
        raise RuntimeError(
            "APPLE_REDIRECT_URI lleva una entrada que no es https://<api>"
            f"{RUTA_DE_VUELTA}; van separadas por comas; no se arranca"
        )
    if not _es_una_clave_p256(normaliza_la_clave_privada(entorno["APPLE_PRIVATE_KEY"])):
        raise RuntimeError("APPLE_PRIVATE_KEY no es una clave .p8 (EC P-256); no se arranca")
    try:
        if not claves_de_cifrado(entorno["APPLE_TOKEN_KEY"]):
            raise ValueError("APPLE_TOKEN_KEY has no entries")
    except ValueError:
        raise RuntimeError(
            "APPLE_TOKEN_KEY lleva una entrada que no es base64 de 32 bytes; no se arranca"
        ) from None


def apple_utilizable(entorno: Mapping[str, str]) -> bool:
    """
    Si Apple se puede usar: todas las variables puestas Y bien escritas.

    Fuera de desarrollo el arranque ya rechazó una mal escrita, así que es lo mismo que
    `apple_configurado`. En desarrollo (donde el arranque no mira Apple), una mal escrita
    deja Apple apagado en vez de romper cada petición que pide el cifrado, Google
    incluido. Se avisa en el log una vez por configuración, con la variable, sin su valor.
    """
    return _utilizable(tuple((entorno.get(v) or "") for v in VARIABLES_DE_APPLE))


@lru_cache(maxsize=8)
def _utilizable(valores: tuple[str, ...]) -> bool:
    entorno = dict(zip(VARIABLES_DE_APPLE, valores, strict=True))
    if not apple_configurado(entorno):
        return False
    try:
        comprueba_la_configuracion_de_apple(entorno)
    except RuntimeError as error:
        # El mensaje nombra la variable, nunca su valor
        logger.warning("Sign in with Apple disabled: %s", error)
        return False
    return True
