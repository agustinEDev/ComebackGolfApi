"""
Apple DTOs - Application Layer

Los cuerpos de «Iniciar sesión con Apple» (ADR-060): entrar, vincular y desvincular. El
código de Apple llega sellado en un ticket (web, PWA y Android) o en claro desde la hoja
nativa de iOS; en los dos casos con el nonce en claro que guardó quien empezó el acceso.
Y el aviso de servidor a servidor de Apple (ADR-062).
"""

from typing import Literal

from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema

from .oauth_dto import GoogleLoginResponseDTO
from .preferences_dto import IdiomaDelAlta

# El nonce en claro: lo genera el front (o la app) y Apple firma su SHA-256 en el id_token
PATRON_DEL_NONCE = r"^[A-Za-z0-9\-._~]+$"
LONGITUD_MINIMA_DEL_NONCE = 16
LONGITUD_MAXIMA_DEL_NONCE = 128
# El ticket sellado más largo que puede salir del sello (sello_de_vuelta.py): 2095
LONGITUD_MAXIMA_DEL_TICKET = 2100
LONGITUD_MAXIMA_DEL_CODIGO = 512
LONGITUD_MAXIMA_DEL_NOMBRE = 100
LONGITUD_MAXIMA_DEL_IDENTITY_TOKEN = 4096


class _ContextoDeLaPeticion(BaseModel):
    """El nonce, y lo que pone la ruta desde la petición (lo que mande el cliente no cuenta)."""

    nonce: str = Field(
        ...,
        min_length=LONGITUD_MINIMA_DEL_NONCE,
        max_length=LONGITUD_MAXIMA_DEL_NONCE,
        pattern=PATRON_DEL_NONCE,
        description="El nonce en claro que se guardó al empezar; Apple firma su SHA-256 (hex)",
    )

    ip_address: SkipJsonSchema[str | None] = Field(default=None, max_length=45)
    user_agent: SkipJsonSchema[str | None] = Field(default=None, max_length=500)
    device_id_from_cookie: SkipJsonSchema[str | None] = None
    installed_app: SkipJsonSchema[bool] = False
    country_code: SkipJsonSchema[str | None] = Field(default=None, max_length=2)


class AppleTicketRequestDTO(_ContextoDeLaPeticion):
    """Entrar o vincular con el ticket de la vuelta (web, PWA y app de Android)."""

    ticket: str = Field(
        ...,
        min_length=1,
        max_length=LONGITUD_MAXIMA_DEL_TICKET,
        description="El ticket de /auth/apple/callback (o /app-callback), tal cual; vale 5 minutos",
    )


class AppleNativeRequestDTO(_ContextoDeLaPeticion):
    """Entrar o vincular desde la hoja nativa de iOS."""

    authorization_code: str = Field(
        ...,
        min_length=1,
        max_length=LONGITUD_MAXIMA_DEL_CODIGO,
        description="El authorizationCode de ASAuthorizationAppleIDCredential",
    )
    identity_token: str | None = Field(
        default=None,
        min_length=1,
        max_length=LONGITUD_MAXIMA_DEL_IDENTITY_TOKEN,
        description=(
            "El identityToken de la hoja. Si el id_token del canje no trae nonce, el nonce "
            "se comprueba en este (que tiene que ser del mismo usuario)"
        ),
    )
    given_name: str | None = Field(
        default=None,
        max_length=LONGITUD_MAXIMA_DEL_NOMBRE,
        description="Nombre, solo la primera vez (Apple no lo vuelve a dar). Solo para el alta",
    )
    family_name: str | None = Field(
        default=None,
        max_length=LONGITUD_MAXIMA_DEL_NOMBRE,
        description="Apellidos, solo la primera vez. Solo para el alta",
    )


class ConIdiomaDelAlta(BaseModel):
    """El idioma de la web, solo en los cuerpos de entrar (ADR-064): lo guarda la cuenta que
    se crea en ese acceso. Vincular no lo lleva."""

    language: IdiomaDelAlta


class AppleTicketLoginRequestDTO(AppleTicketRequestDTO, ConIdiomaDelAlta):
    """Entrar o darse de alta con el ticket, con el idioma de la web."""


class AppleNativeLoginRequestDTO(AppleNativeRequestDTO, ConIdiomaDelAlta):
    """Entrar o darse de alta desde la hoja nativa de iOS, con el idioma de la app."""


class AppleLoginResponseDTO(GoogleLoginResponseDTO):
    """Como la de Google, y si a la cuenta le falta el nombre."""

    name_missing: bool = Field(
        default=False,
        description=(
            "La cuenta no tiene nombre o apellidos (Apple no los dio, o no eran válidos): "
            "el front lleva a completar el perfil."
        ),
    )


class LinkAppleAccountResponseDTO(BaseModel):
    """Apple vinculado."""

    message: str = Field(..., description="Mensaje de confirmación")
    provider: str = Field(..., description="Proveedor vinculado: apple")
    provider_email: str = Field(
        ..., description="El correo que da Apple (puede ser de reenvío, privaterelay)"
    )


class UnlinkAppleAccountRequestDTO(BaseModel):
    """Desvincular Apple: el usuario autenticado y la red, para el log."""

    user_id: str = Field(..., min_length=1)
    ip_address: str | None = Field(default=None, max_length=45)
    user_agent: str | None = Field(default=None, max_length=500)


class UnlinkAppleAccountResponseDTO(BaseModel):
    """Apple desvinculado."""

    message: str = Field(..., description="Mensaje de confirmación")
    provider: str = Field(..., description="Proveedor desvinculado: apple")


# Un aviso de Apple es un JWT de 1 o 2 KB; el cuerpo entero ya lo corta el tope general
LONGITUD_MAXIMA_DEL_AVISO = 8192


class AppleNotificationBodyDTO(BaseModel):
    """El cuerpo que manda Apple a /auth/apple/notifications (ADR-062)."""

    payload: str = Field(
        ...,
        min_length=1,
        max_length=LONGITUD_MAXIMA_DEL_AVISO,
        description="El JWT firmado por Apple con el evento",
    )


class HandleAppleNotificationRequestDTO(BaseModel):
    """Lo que recibe el caso de uso: el aviso y, para el log, la red."""

    payload: str = Field(..., min_length=1, max_length=LONGITUD_MAXIMA_DEL_AVISO)
    ip_address: str | None = Field(default=None, max_length=45)
    user_agent: str | None = Field(default=None, max_length=500)


class HandleAppleNotificationResponseDTO(BaseModel):
    """
    Qué se hizo con un aviso válido: `deleted` (la cuenta solo entraba con Apple y se
    borró), `deletion_pending` (lo mismo, pero algo la retiene: se borrará sola),
    `unlinked` (Apple quitado y sesiones cerradas), `recorded` (reenvío del correo apuntado)
    o `ignored` (sin vínculo, evento anterior al vínculo o tipo desconocido). No sale de la
    API: a Apple se le responde siempre lo mismo.
    """

    result: Literal["deleted", "deletion_pending", "unlinked", "recorded", "ignored"]
