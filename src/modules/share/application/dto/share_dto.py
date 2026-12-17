"""DTOs de compartir (ADR-068)."""

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field

from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme


class CreateShareRequestDTO(BaseModel):
    """Lo que llega de la ruta: el cuerpo y lo de la cuenta de la sesión."""

    user_id: UUID
    is_admin: bool
    # El nombre visible tal cual (alias, o nombre y apellidos); la instantánea lo corta
    sharer_name: str
    kind: ShareKind
    scope: ShareScope
    target_id: UUID | None = None
    subject_id: UUID | None = None
    theme: Theme
    language: str | None = Field(None, max_length=35)
    account_language: str | None = None
    time_zone: str | None = Field(None, max_length=64)
    account_time_zone: str | None = None


class CreateShareResponseDTO(BaseModel):
    """El enlace para compartir, las rutas de sus dos imágenes y el mensaje del ordenador."""

    url: str = Field(..., description="La página pública: <web>/c/<referencia>. No caduca.")
    image_paths: dict[str, str] = Field(
        ..., description="Ruta de la imagen de cada tema (light, dark), en esta API."
    )
    text: str = Field(..., description="El mensaje con el enlace, para WhatsApp Web.")


class PublicShareRequestDTO(BaseModel):
    """Quién abre (opcional) y la referencia del enlace."""

    referencia: str
    viewer_id: UUID | None = None


class EstadoDelCompartido(StrEnum):
    """OK: se enseña; GONE: lo compartido ya no existe (página genérica)."""

    OK = "OK"
    GONE = "GONE"


class PublicShareResponseDTO(BaseModel):
    """La ficha mínima: lo que ya dice la imagen y nada más. GONE, solo el estado."""

    state: EstadoDelCompartido
    kind: ShareKind | None = None
    scope: ShareScope | None = None
    theme: Theme | None = None
    language: str | None = None
    label: str | None = Field(None, description="«Clasificación general».")
    chip: str | None = Field(None, description="«En juego · 13:40» o «Final».")
    title: str | None = Field(None, description="El torneo.")
    subtitle: str | None = None
    sharer_name: str | None = Field(None, description="Como se le ve en la app (su alias).")
    headline: str | None = Field(None, description="«Agustín te ha compartido…».")
    image_path: str | None = Field(None, description="Ruta de la imagen en esta API.")
    open_path: str | None = Field(
        None, description="Solo con sesión: la pantalla del destino en la web (aplica su regla)."
    )


class ShareImageRequestDTO(BaseModel):
    """La referencia y el tema; sin `pintar` (un HEAD), solo lo que ya esté pintado."""

    referencia: str
    theme: Theme
    pintar: bool = True


class ShareImageResponseDTO(BaseModel):
    """El PNG; None si no se pidió pintar y no estaba ya pintado."""

    datos: bytes | None
