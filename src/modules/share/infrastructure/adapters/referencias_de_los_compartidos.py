"""
Las referencias de los enlaces /c/ (ADR-069): 24 bytes aleatorios en base64url (32
caracteres, 192 bits) y su huella SHA-256, lo único que se guarda.

No es el token firmado de los enlaces de invitación (ADR-066): ese depende de
`SECRET_KEY`, y cambiarla anularía estos enlaces, que no caducan. Un SHA-256 basta: la
referencia ya es aleatoria y larga, no una contraseña que se pueda adivinar.
"""

import hashlib
import re
import secrets

from src.modules.share.application.ports.servicios_port import IReferenciasDeLosCompartidos

_BYTES = 24
_FORMA = re.compile(r"[A-Za-z0-9_-]{32}")


class ReferenciasDeLosCompartidos(IReferenciasDeLosCompartidos):
    """Referencias aleatorias y su huella."""

    def nueva(self) -> str:
        return secrets.token_urlsafe(_BYTES)

    def huella(self, referencia: str) -> str | None:
        if not _FORMA.fullmatch(referencia):
            return None
        return hashlib.sha256(referencia.encode("ascii")).hexdigest()
