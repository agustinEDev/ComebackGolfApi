"""
Piezas de prueba de «Iniciar sesión con Apple» (ADR-060): un Apple falso que nunca sale a
la red, el cifrado y el sello de verdad con una clave de prueba, y una cuenta.
"""

import os
from dataclasses import dataclass, field

from src.modules.user.application.ports.apple_sign_in_service_interface import (
    AppleSignInError,
    ClienteDeApple,
    IAppleSignInService,
)
from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.security.cifrado_de_secretos import CifradoDeSecretos
from src.modules.user.infrastructure.security.sello_de_vuelta import SelloDeVuelta

SERVICES_ID = "com.comebackgolf.signin"
BUNDLE_ID = "com.comebackgolf.app"
NONCE = "n" * 32
CLAVE_DE_PRUEBA = os.urandom(32)


def cifrado() -> CifradoDeSecretos:
    """El cifrado de verdad, con una clave de prueba."""
    return CifradoDeSecretos([CLAVE_DE_PRUEBA])


def sello() -> SelloDeVuelta:
    """El sello de verdad sobre ese cifrado."""
    return SelloDeVuelta(cifrado())


@dataclass
class Canje:
    """Una llamada a `canjea`, para comprobar qué se pasó."""

    code: str
    cliente: ClienteDeApple
    raw_nonce: str
    from_app: bool
    identity_token: str | None = None


@dataclass
class AppleFalso(IAppleSignInService):
    """Apple sin red: devuelve la identidad que se le diga y apunta cada llamada."""

    sub: str = "apple-sub-1"
    email: str | None = "ana@example.com"
    email_verified: bool = True
    is_private_email: bool = False
    refresh_token: str = "apple-refresh-1"
    falla_el_canje: bool = False
    falla_la_revocacion: bool = False
    canjes: list[Canje] = field(default_factory=list)
    revocados: list[tuple[str, str]] = field(default_factory=list)

    async def canjea(
        self,
        code: str,
        *,
        cliente: ClienteDeApple,
        raw_nonce: str,
        from_app: bool = False,
        identity_token: str | None = None,
    ) -> IdentidadExterna:
        self.canjes.append(Canje(code, cliente, raw_nonce, from_app, identity_token))
        if self.falla_el_canje:
            raise AppleSignInError("Invalid Apple id_token")
        return IdentidadExterna(
            provider=OAuthProvider.APPLE,
            subject=self.sub,
            email=self.email,
            email_verified=self.email_verified,
            first_name="",
            last_name="",
            is_private_email=self.is_private_email,
            refresh_token=self.refresh_token,
            client_id=SERVICES_ID if cliente == ClienteDeApple.WEB else BUNDLE_ID,
        )

    async def revoca(self, refresh_token: str, client_id: str) -> None:
        if self.falla_la_revocacion:
            raise AppleSignInError("Apple did not revoke")
        self.revocados.append((refresh_token, client_id))


def cuenta(
    email: str = "ana@example.com", *, con_contrasena: bool = True, verificada: bool = True
) -> User:
    """Una cuenta con contraseña (o solo de un proveedor), verificada o no."""
    if not con_contrasena:
        return User.create_from_oauth("Ana", "Lopez", email, email_verified=verificada)
    user = User.create(
        first_name="Ana", last_name="Lopez", email_str=email, plain_password="SecureP@ssw0rd123!"
    )
    if verificada:
        user.confirm_email_ownership()
    return user
