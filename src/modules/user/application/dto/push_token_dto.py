"""
DTOs de los tokens de avisos (ADR-063).

El cuerpo de `PUT /users/me/push-token` trae la plataforma, el token y, en iOS, el
entorno de APNs. El dispositivo NO viene en el cuerpo: es el de la sesión (el `did` del
token de acceso, ya comprobado por `get_current_user`).
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.modules.user.domain.value_objects.push_token import MAX_LONGITUD_DEL_TOKEN


class PushTokenBodyDTO(BaseModel):
    """Lo que manda la app al registrarse para recibir avisos."""

    model_config = ConfigDict(extra="forbid")

    platform: Literal["IOS", "ANDROID"] = Field(..., description="IOS or ANDROID")
    token: str = Field(
        ...,
        repr=False,
        min_length=1,
        max_length=MAX_LONGITUD_DEL_TOKEN,
        description="The APNs device token (iOS) or the FCM registration token (Android).",
    )
    apns_environment: Literal["production", "sandbox"] | None = Field(
        None, description="iOS only: the APNs environment of the token (production by default)."
    )


class RegisterPushTokenRequestDTO(BaseModel):
    """Guardar el token para el dispositivo de la sesión."""

    user_id: str
    device_id: str
    # El `iat` del token de acceso: un acceso de antes de cerrar las sesiones del
    # dispositivo (en carrera con un cierre de sesión) no vuelve a poner el token
    access_issued_at: float | None
    platform: str
    token: str = Field(..., repr=False)
    apns_environment: str | None = None
    # Para el log de seguridad, si el token pasa de otra cuenta
    ip_address: str | None = None
    user_agent: str | None = None


class DeletePushTokenRequestDTO(BaseModel):
    """Quitar el token del dispositivo de la sesión."""

    user_id: str
    device_id: str


class RegisterPushTokenResponseDTO(BaseModel):
    """El token quedó guardado para ese dispositivo. Nunca lleva el token."""

    device_id: str


class DeletePushTokenResponseDTO(BaseModel):
    """Si había un token que quitar."""

    removed: bool
