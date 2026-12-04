"""
OAuth DTOs - Application Layer

DTOs para los endpoints de Google OAuth (login, link, unlink).
"""

from pydantic import BaseModel, Field, StrictBool, model_validator
from pydantic.json_schema import SkipJsonSchema

from src.modules.user.domain.value_objects.codigo_de_borrado import CIFRAS_DEL_CODIGO

from .preferences_dto import IdiomaDelAlta
from .user_dto import UserResponseDTO

# PKCE (FE-02, fase 3 del plan a 9): el verifier es obligatorio desde la 2.58.0


class GoogleLoginRequestDTO(BaseModel):
    """Request DTO para login/registro con Google."""

    authorization_code: str = Field(
        ..., min_length=1, description="Authorization code de Google OAuth"
    )
    code_verifier: str = Field(
        ...,
        min_length=43,
        max_length=128,
        pattern=r"^[A-Za-z0-9\-._~]+$",
        description=(
            "PKCE (RFC 7636): el verifier del code_challenge con el que se pidió el "
            "código. Obligatorio desde la 2.58.0."
        ),
    )
    from_app: StrictBool = Field(
        default=False,
        description=(
            "El código se pidió desde la app de las tiendas, con su dirección de retorno "
            "(`/auth/google/app-callback`, ADR-058). Solo un booleano: la dirección la "
            "pone el servidor."
        ),
    )
    # El idioma de la web, guardado solo si este acceso crea la cuenta (ADR-064)
    language: IdiomaDelAlta
    # Campos inyectados por la ruta (no vienen del body)
    ip_address: str | None = Field(None, description="IP del cliente (inyectada por la ruta)")
    user_agent: str | None = Field(
        None, description="User-Agent del cliente (inyectado por la ruta)"
    )
    device_id_from_cookie: str | None = Field(
        None, description="Device ID desde cookie httpOnly (inyectado por la ruta)"
    )
    installed_app: bool = Field(
        default=False,
        description="La app instalada (PWA), por la cabecera X-App-Mode: standalone (BE #737)",
    )
    country_code: str | None = Field(
        default=None,
        max_length=2,
        description="País (ISO 3166 alfa-2) que da Cloudflare, solo con su secreto (BE #737)",
    )


class GoogleLoginResponseDTO(BaseModel):
    """Response DTO para login/registro con Google."""

    # Los tokens, solo para las cookies httpOnly de la ruta: ni en el cuerpo ni en el
    # esquema (F-03, 2.58.0)
    access_token: str = Field(..., exclude=True)
    refresh_token: str = Field(..., exclude=True)
    csrf_token: str = Field(
        ...,
        description="Token CSRF para double-submit (vale lo que el refresh token más 1 h; su cookie dura 15 minutos)",
    )
    user: UserResponseDTO = Field(..., description="Información del usuario autenticado")
    is_new_user: bool = Field(
        default=False,
        description="True si el usuario fue creado en este login. Frontend debe redirigir a completar perfil.",
    )
    # El dispositivo de la sesión: toda sesión tiene uno (BE #737)
    device_id: str = Field(..., description="ID del dispositivo de esta sesión")


class ReauthenticateRequestDTO(BaseModel):
    """
    Antes de vincular o desvincular un proveedor (BE #753): la contraseña actual, o sin
    ella (cuentas solo de Google o Apple) el código del correo de
    POST /auth/reauthenticate/code (ADR-061). Exactamente uno de los dos (422 si no).
    """

    password: str | None = Field(
        None,
        min_length=1,
        max_length=128,
        description="La contraseña actual (cuentas con contraseña).",
    )
    code: str | None = Field(
        None,
        pattern=rf"^[0-9]{{{CIFRAS_DEL_CODIGO}}}$",
        description="El código de 6 cifras del correo (cuentas sin contraseña, ADR-061).",
    )
    # Para el log de seguridad: la ruta los pone desde la petición; lo del cliente no cuenta
    ip_address: SkipJsonSchema[str | None] = Field(default=None, max_length=45)
    user_agent: SkipJsonSchema[str | None] = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _exactamente_uno(self) -> "ReauthenticateRequestDTO":
        """Ni los dos ni ninguno: 422."""
        if (self.password is None) == (self.code is None):
            raise ValueError("Send exactly one of 'password' or 'code'.")
        return self


class RequestReauthenticationCodeResponseDTO(BaseModel):
    """El código va por correo; aquí solo el aviso y cuánto vale (ADR-061)."""

    message: str
    expires_in: int = Field(..., description="Segundos que vale el código")


class ReauthenticateResponseDTO(BaseModel):
    """La marca queda en una cookie httpOnly; aquí, cuánto dura."""

    expires_in: int = Field(..., description="Segundos que vale la marca")


class LinkGoogleAccountRequestDTO(BaseModel):
    """Request DTO para vincular cuenta de Google a usuario existente."""

    authorization_code: str = Field(
        ..., min_length=1, description="Authorization code de Google OAuth"
    )
    code_verifier: str = Field(
        ...,
        min_length=43,
        max_length=128,
        pattern=r"^[A-Za-z0-9\-._~]+$",
        description=(
            "PKCE (RFC 7636): el verifier del code_challenge con el que se pidió el "
            "código. Obligatorio desde la 2.58.0."
        ),
    )
    from_app: StrictBool = Field(
        default=False,
        description=(
            "El código se pidió desde la app de las tiendas, con su dirección de retorno "
            "(`/auth/google/app-callback`, ADR-058). Solo un booleano: la dirección la "
            "pone el servidor."
        ),
    )
    # Para el log de seguridad (#750 punto 3): la ruta los pone siempre desde la
    # petición, como en el login; lo que mande el cliente no cuenta
    # Fuera del esquema público, como en el desbloqueo
    ip_address: SkipJsonSchema[str | None] = Field(default=None, max_length=45)
    user_agent: SkipJsonSchema[str | None] = Field(default=None, max_length=500)


class LinkGoogleAccountResponseDTO(BaseModel):
    """Response DTO para vinculación de cuenta Google."""

    message: str = Field(..., description="Mensaje de confirmación")
    provider: str = Field(..., description="Proveedor OAuth vinculado")
    provider_email: str = Field(..., description="Email de la cuenta Google vinculada")


class UnlinkGoogleAccountRequestDTO(BaseModel):
    """Request DTO para desvincular la cuenta de Google del usuario autenticado."""

    user_id: str = Field(..., min_length=1, description="ID del usuario autenticado (del JWT)")
    # Para el log de seguridad, como al vincular: la ruta los pone desde la petición, y
    # sin cabecera válida llegan a None (el log dice «unknown»)
    ip_address: str | None = Field(default=None, max_length=45)
    user_agent: str | None = Field(default=None, max_length=500)


class UnlinkGoogleAccountResponseDTO(BaseModel):
    """Response DTO para desvinculación de cuenta Google."""

    message: str = Field(..., description="Mensaje de confirmación")
    provider: str = Field(..., description="Proveedor OAuth desvinculado")
