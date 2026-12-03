"""
Cifrado de secretos con AES-256-GCM (ADR-060), el adaptador de ICifradoDeSecretos.

Formato: `<id de la clave>.<base64url(nonce de 12 bytes + cifrado + etiqueta)>`, en
ASCII seguro para una URL. El id son los 8 primeros hexadecimales del SHA-256 de la
clave: dice con cuál se cifró sin revelarla, y permite rotarla (APPLE_TOKEN_KEY con la
nueva delante y la vieja detrás). Los datos asociados son el contexto y el id: un
cifrado de un uso no se abre como si fuera de otro.
"""

import base64
import binascii
import hashlib
import os
import re
from collections.abc import Sequence

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from src.modules.user.application.ports.cifrado_de_secretos_port import (
    ICifradoDeSecretos,
    SecretoIlegibleError,
)
from src.modules.user.infrastructure.security.claves_de_apple import (
    LONGITUD_DE_LA_CLAVE_DE_CIFRADO,
    claves_de_cifrado,
)

_LONGITUD_DEL_NONCE = 12
# Tope de un cifrado, antes de decodificarlo: holgado para un refresh token de Apple o un
# ticket (cientos de caracteres), y corta lo que llegue enorme por una URL o un cuerpo
LONGITUD_MAXIMA_DEL_CIFRADO = 4096
_BASE64URL = re.compile(r"^[A-Za-z0-9_-]+$")


def id_de_la_clave(clave: bytes) -> str:
    """El id público de una clave: 8 hexadecimales de su SHA-256."""
    return hashlib.sha256(clave).hexdigest()[:8]


def _b64(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode("ascii")


def _de_b64(texto: str) -> bytes:
    """base64url sin relleno, estricta: un carácter de fuera es un error, no se salta."""
    if not _BASE64URL.match(texto) or len(texto) % 4 == 1:
        raise ValueError("Not base64url")
    estandar = texto.replace("-", "+").replace("_", "/") + "=" * (-len(texto) % 4)
    return base64.b64decode(estandar, validate=True)


class CifradoDeSecretos(ICifradoDeSecretos):
    """AES-256-GCM con contexto, y varias claves para rotar (la primera cifra)."""

    def __init__(self, claves: Sequence[bytes]):
        if not claves:
            raise ValueError("At least one encryption key is required")
        if any(len(c) != LONGITUD_DE_LA_CLAVE_DE_CIFRADO for c in claves):
            raise ValueError("Encryption keys must be 32 bytes")
        ids = [id_de_la_clave(c) for c in claves]
        if len(set(ids)) != len(ids):
            # La misma clave dos veces (o, casi imposible, dos con el mismo id)
            raise ValueError("Duplicate encryption key")
        self._actual = ids[0]
        self._claves = {i: AESGCM(c) for i, c in zip(ids, claves, strict=True)}

    @classmethod
    def desde_la_configuracion(cls, valor: str) -> "CifradoDeSecretos":
        """Desde APPLE_TOKEN_KEY (base64 de 32 bytes, separadas por comas)."""
        return cls(claves_de_cifrado(valor))

    @staticmethod
    def _datos_asociados(contexto: bytes, id_clave: str) -> bytes:
        return contexto + b"\x00" + id_clave.encode("ascii")

    def cifra(self, texto: str, *, contexto: bytes) -> str:
        nonce = os.urandom(_LONGITUD_DEL_NONCE)
        cifrado = self._claves[self._actual].encrypt(
            nonce, texto.encode("utf-8"), self._datos_asociados(contexto, self._actual)
        )
        return f"{self._actual}.{_b64(nonce + cifrado)}"

    def descifra(self, cifrado: str, *, contexto: bytes) -> str:
        if len(cifrado) > LONGITUD_MAXIMA_DEL_CIFRADO:
            raise SecretoIlegibleError("Unreadable secret")
        id_clave, _, cuerpo = cifrado.partition(".")
        aes = self._claves.get(id_clave)
        if aes is None or not cuerpo:
            raise SecretoIlegibleError("Unreadable secret")
        try:
            crudo = _de_b64(cuerpo)
            if len(crudo) <= _LONGITUD_DEL_NONCE:
                raise SecretoIlegibleError("Unreadable secret")
            claro = aes.decrypt(
                crudo[:_LONGITUD_DEL_NONCE],
                crudo[_LONGITUD_DEL_NONCE:],
                self._datos_asociados(contexto, id_clave),
            )
            return claro.decode("utf-8")
        except (InvalidTag, binascii.Error, ValueError) as error:
            if isinstance(error, SecretoIlegibleError):
                raise
            raise SecretoIlegibleError("Unreadable secret") from None
