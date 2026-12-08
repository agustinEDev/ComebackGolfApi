"""
La configuración de «Iniciar sesión con Apple» (ADR-060): qué variables hay, cuándo está
activado y qué se comprueba al arrancar fuera de desarrollo.

Apple está activado solo con TODAS las variables puestas. Fuera de desarrollo, con
alguna puesta y otra no, la app no arranca (una configuración a medias se veía como un
botón que siempre falla); y con todas, cada una tiene que tener su forma. Los mensajes
dicen qué variable falla, nunca su valor: la clave privada y la de cifrado son secretos.
"""

import logging
import re
from collections.abc import Mapping
from functools import lru_cache
from urllib.parse import urlsplit

from src.modules.user.infrastructure.security.claves_de_apple import (
    LONGITUD_DE_LA_CLAVE_DE_CIFRADO,
    RUTA_DE_VUELTA,
    RUTA_DE_VUELTA_DE_LA_APP,
    claves_de_cifrado,
    normaliza_la_clave_privada,
)
from src.shared.infrastructure.listas import en_lista

__all__ = [
    "DNS_INVERSO",
    "ID_DE_APPLE",
    "LONGITUD_DE_LA_CLAVE_DE_CIFRADO",
    "RUTA_DE_VUELTA",
    "RUTA_DE_VUELTA_DE_LA_APP",
    "VARIABLES_DE_APPLE",
    "VARIABLES_PROPIAS_DE_APPLE",
    "apple_configurado",
    "apple_utilizable",
    "claves_de_cifrado",
    "comprueba_la_configuracion_de_apple",
    "en_lista",
    "es_una_clave_p256",
    "normaliza_la_clave_privada",
]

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
# Las que son SOLO de «Iniciar sesión con Apple»: el Team ID y el bundle id también los usa
# APNs (ADR-063), así que con solo esos dos Apple no está configurado, ni a medias
VARIABLES_PROPIAS_DE_APPLE = tuple(
    v for v in VARIABLES_DE_APPLE if v not in ("APPLE_TEAM_ID", "APPLE_BUNDLE_ID")
)


# El Team ID y el Key ID de Apple: 10 letras mayúsculas o cifras
ID_DE_APPLE = re.compile(r"^[A-Z0-9]{10}$")
# Un identificador en DNS inverso (com.comebackgolf.app)
DNS_INVERSO = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")


def apple_configurado(entorno: Mapping[str, str]) -> bool:
    """Si están TODAS las variables de Apple (con algo que no sean espacios)."""
    return all((entorno.get(v) or "").strip() for v in VARIABLES_DE_APPLE)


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


def es_una_clave_p256(pem: str) -> bool:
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
    Fuera de desarrollo: o ninguna variable propia de Apple (APPLE_TEAM_ID y
    APPLE_BUNDLE_ID solas pueden ser de APNs), o todas y bien escritas.

    Raises:
        RuntimeError: Con la variable que falla, nunca su valor
    """
    puestas = [v for v in VARIABLES_DE_APPLE if (entorno.get(v) or "").strip()]
    # Sin ninguna de las suyas, no hay Apple: los ids compartidos pueden ser de APNs
    if not any(v in puestas for v in VARIABLES_PROPIAS_DE_APPLE):
        return
    if len(puestas) != len(VARIABLES_DE_APPLE):
        faltan = ", ".join(v for v in VARIABLES_DE_APPLE if v not in puestas)
        raise RuntimeError(f"Apple configurado a medias: faltan {faltan}; no se arranca")
    for nombre in ("APPLE_TEAM_ID", "APPLE_KEY_ID"):
        if not ID_DE_APPLE.match(entorno[nombre].strip()):
            raise RuntimeError(f"{nombre} no son 10 letras mayúsculas o cifras; no se arranca")
    for nombre in ("APPLE_SERVICES_ID", "APPLE_BUNDLE_ID"):
        if not DNS_INVERSO.match(entorno[nombre].strip()):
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
    if not es_una_clave_p256(normaliza_la_clave_privada(entorno["APPLE_PRIVATE_KEY"])):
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
