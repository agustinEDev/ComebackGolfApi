"""
El token de los enlaces de invitación, con HMAC (ADR-066).

`token = b64url(id) + "." + b64url(HMAC-SHA256(k, id)[:16])`, con `k` derivada de
`SECRET_KEY` con HKDF (`info = "invite-links/v1"`): sin variable nueva en Render y sin
reutilizar la clave de las sesiones tal cual. No se guarda nada secreto: una copia de la
BD no da tokens que funcionen. La comparación, en tiempo constante.
"""

import base64
import binascii
import hashlib
import hmac
import uuid

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from src.modules.invite_link.application.ports.invite_link_signer_port import IInviteLinkSigner
from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId

INFO = b"invite-links/v1"
LARGO_DEL_MAC = 16
# 16 bytes en base64url sin relleno: 22 caracteres
LARGO_DE_UNA_PARTE = 22


def _b64(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode("ascii")


def _de_b64(texto: str) -> bytes | None:
    if len(texto) != LARGO_DE_UNA_PARTE or not texto.isascii():
        return None
    try:
        datos = base64.urlsafe_b64decode(texto + "==")
    except (binascii.Error, ValueError):
        return None
    # Solo la forma canónica: con los bits sobrantes del último carácter cambiados
    # decodifica igual, y un enlace tendría varios tokens
    return datos if _b64(datos) == texto else None


class HmacInviteLinkSigner(IInviteLinkSigner):
    """Firma y comprueba con la clave derivada de la del servidor."""

    def __init__(self, secret_key: str):
        self._clave = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=INFO).derive(
            secret_key.encode("utf-8")
        )

    def _mac(self, crudo: bytes) -> bytes:
        return hmac.new(self._clave, crudo, hashlib.sha256).digest()[:LARGO_DEL_MAC]

    def sign(self, link_id: InviteLinkId) -> str:
        crudo = link_id.value.bytes
        return f"{_b64(crudo)}.{_b64(self._mac(crudo))}"

    def verify(self, token: str) -> InviteLinkId | None:
        partes = token.split(".")
        if len(partes) != 2:  # noqa: PLR2004 - el id y el MAC
            return None
        crudo, mac = (_de_b64(p) for p in partes)
        if crudo is None or mac is None or len(crudo) != 16 or len(mac) != LARGO_DEL_MAC:  # noqa: PLR2004
            return None
        if not hmac.compare_digest(mac, self._mac(crudo)):
            return None
        return InviteLinkId(uuid.UUID(bytes=crudo))
