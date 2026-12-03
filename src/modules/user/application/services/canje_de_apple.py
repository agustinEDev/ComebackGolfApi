"""
El código de Apple de una petición, canjeado (ADR-060): lo comparten entrar y vincular.

El código llega de dos formas:
- Sellado en el ticket de la vuelta (web, PWA y app de Android, cliente WEB). El ticket
  dice si volvió por la vuelta de la app, que Apple exige igual en el canje, y trae el
  nombre la primera vez.
- En claro desde la hoja nativa de iOS (cliente NATIVO), con el nombre en el cuerpo.

El nombre solo vale para dar de alta una cuenta, y solo si es un nombre de verdad: nunca
se inventa uno ni se usa el correo (que puede ser de reenvío). Sin nombre válido, la
cuenta queda sin él y el front lleva a completar el perfil.
"""

from dataclasses import dataclass, field, replace

from src.modules.user.application.dto.apple_dto import (
    AppleNativeRequestDTO,
    AppleTicketRequestDTO,
)
from src.modules.user.application.ports.apple_sign_in_service_interface import (
    AppleSignInError,
    ClienteDeApple,
    IAppleSignInService,
)
from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.application.ports.sello_de_vuelta_port import (
    ISelloDeVuelta,
    TicketInvalidoError,
)
from src.shared.application.validation import NameValidator, sanitize_html

# La columna de la base de datos (users.first_name y last_name, String(50))
LONGITUD_MAXIMA_DEL_NOMBRE_GUARDADO = 50

PeticionDeApple = AppleTicketRequestDTO | AppleNativeRequestDTO


class AppleAuthFailedError(ValueError):
    """El ticket, el código o el id_token no valen (caducado, manipulado, nonce que no
    casa, Apple sin responder). La ruta responde 400 APPLE_AUTH_FAILED, sin decir cuál."""


class AppleEmailMissingError(ValueError):
    """Apple no dio correo y no hay vínculo: ni alta ni vínculo (APPLE_EMAIL_MISSING)."""


@dataclass(frozen=True)
class CodigoDeApple:
    """El código y con qué cliente canjearlo, y el nombre si vino."""

    code: str = field(repr=False)
    cliente: ClienteDeApple
    from_app: bool
    first_name: str | None = field(default=None, repr=False)
    last_name: str | None = field(default=None, repr=False)
    # Solo de la hoja nativa: el identityToken, por si el canje no trae el nonce
    identity_token: str | None = field(default=None, repr=False)


def codigo_de_la_peticion(peticion: PeticionDeApple, sello: ISelloDeVuelta) -> CodigoDeApple:
    """
    El código de la petición: abre el ticket o toma el de la hoja nativa.

    Raises:
        AppleAuthFailedError: El ticket no vale (caducado, manipulado o mal formado)
    """
    if isinstance(peticion, AppleNativeRequestDTO):
        return CodigoDeApple(
            code=peticion.authorization_code,
            cliente=ClienteDeApple.NATIVO,
            from_app=False,
            first_name=peticion.given_name,
            last_name=peticion.family_name,
            identity_token=peticion.identity_token,
        )
    try:
        vuelta = sello.abre(peticion.ticket)
    except TicketInvalidoError:
        raise AppleAuthFailedError("Invalid Apple return ticket") from None
    return CodigoDeApple(
        code=vuelta.code,
        cliente=ClienteDeApple.WEB,
        from_app=vuelta.from_app,
        first_name=vuelta.first_name,
        last_name=vuelta.last_name,
    )


async def canjea(
    apple: IAppleSignInService, codigo: CodigoDeApple, raw_nonce: str
) -> IdentidadExterna:
    """
    La identidad de Apple, con el nombre que vino (si es válido).

    Raises:
        AppleAuthFailedError: Apple no canjeó el código o el id_token no vale
    """
    try:
        identidad = await apple.canjea(
            codigo.code,
            cliente=codigo.cliente,
            raw_nonce=raw_nonce,
            from_app=codigo.from_app,
            identity_token=codigo.identity_token,
        )
    except AppleSignInError:
        raise AppleAuthFailedError("Apple sign-in failed") from None
    return replace(
        identidad,
        first_name=nombre_valido(codigo.first_name),
        last_name=nombre_valido(codigo.last_name),
    )


def nombre_valido(nombre: str | None) -> str:
    """
    El nombre, si es uno de verdad (las reglas del registro y lo que cabe en la base de
    datos); si no, vacío. Nunca se arregla ni se recorta: uno a medias no es el suyo.
    """
    if not nombre:
        return ""
    limpio = sanitize_html(nombre)
    if not limpio:
        return ""
    try:
        valido = NameValidator.validate(limpio)
    except ValueError:
        return ""
    if len(valido) > LONGITUD_MAXIMA_DEL_NOMBRE_GUARDADO:
        return ""
    return valido


def le_falta_el_nombre(first_name: str, last_name: str) -> bool:
    """Si a la cuenta le falta el nombre o los apellidos (el front pide completarlos)."""
    return not first_name.strip() or not last_name.strip()
