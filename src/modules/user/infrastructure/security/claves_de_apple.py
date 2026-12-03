"""
Lo que necesitan los adaptadores de Apple de su configuración (ADR-060), sin importar
`src.config`: las rutas de vuelta de la API, la clave .p8 normalizada y las claves de
cifrado de APPLE_TOKEN_KEY. `src.config.configuracion_de_apple` las reexporta y añade las
comprobaciones del arranque.
"""

import base64
import binascii

from src.shared.infrastructure.listas import en_lista

# La ruta a la que vuelve Apple en la API (la de la app de Android sale de esta)
RUTA_DE_VUELTA = "/api/v1/auth/apple/callback"
RUTA_DE_VUELTA_DE_LA_APP = "/api/v1/auth/apple/app-callback"

LONGITUD_DE_LA_CLAVE_DE_CIFRADO = 32  # bytes: AES-256


def normaliza_la_clave_privada(pem: str | None) -> str:
    """
    La clave .p8 tal como la quiere `cryptography`.

    En el panel de Render (y en un .env de una línea) llega con `\\n` literales en vez
    de saltos de línea, o entre comillas: se arregla aquí, una vez.
    """
    texto = (pem or "").strip().strip('"').strip("'").replace("\\n", "\n").strip()
    return f"{texto}\n" if texto else ""


def claves_de_cifrado(valor: str | None) -> list[bytes]:
    """
    Las claves de APPLE_TOKEN_KEY: base64 de 32 bytes, separadas por comas.

    La primera cifra; todas descifran. Para rotarla se pone la nueva delante y se deja la
    vieja detrás: un token solo se vuelve a cifrar con la nueva cuando su dueño entra otra
    vez con Apple, así que las viejas no se quitan nunca (quitarla deja sin revocar lo
    que cifró).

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
