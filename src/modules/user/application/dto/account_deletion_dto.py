"""
DTOs del borrado de la propia cuenta (1 dic 2026).

Con contraseña, se confirma con ella; sin contraseña (solo Google), con el código de 6
cifras que llega por correo (POST /users/me/deletion-code).
"""

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from src.modules.user.application.dto.user_dto import (
    IP_ADDRESS_DESCRIPTION,
    USER_AGENT_DESCRIPTION,
)
from src.modules.user.domain.value_objects.codigo_de_borrado import CIFRAS_DEL_CODIGO
from src.shared.application.validation import FieldLimits

PATRON_DEL_CODIGO = rf"^\d{{{CIFRAS_DEL_CODIGO}}}$"


class DeleteOwnAccountBodyDTO(BaseModel):
    """El cuerpo de POST /users/me/delete: la contraseña o el código, exactamente uno."""

    password: str | None = Field(
        None,
        min_length=1,
        max_length=FieldLimits.PASSWORD_MAX_LENGTH,
        description="La contraseña actual (cuentas con contraseña).",
    )
    code: str | None = Field(
        None,
        pattern=PATRON_DEL_CODIGO,
        description="El código de 6 cifras del correo (cuentas sin contraseña).",
    )

    @model_validator(mode="after")
    def _exactamente_uno(self) -> "DeleteOwnAccountBodyDTO":
        """Ni los dos ni ninguno: 422."""
        if (self.password is None) == (self.code is None):
            raise ValueError("Send exactly one of 'password' or 'code'.")
        return self


class DeleteOwnAccountRequestDTO(BaseModel):
    """Lo que recibe el caso de uso: quién, con qué confirma y desde dónde."""

    user_id: str
    password: str | None = Field(None, max_length=FieldLimits.PASSWORD_MAX_LENGTH)
    code: str | None = Field(None, pattern=PATRON_DEL_CODIGO)
    ip_address: str | None = Field(None, max_length=45, description=IP_ADDRESS_DESCRIPTION)
    user_agent: str | None = Field(None, max_length=500, description=USER_AGENT_DESCRIPTION)


class DeleteOwnAccountResponseDTO(BaseModel):
    """
    Qué ha pasado: `deleted` (borrada ya) o `deactivated` (tenía actividad de la que
    dependen otros: queda desactivada y el resto se suprime en el plazo de la política
    de privacidad).
    """

    result: Literal["deleted", "deactivated"]


class RequestDeletionCodeRequestDTO(BaseModel):
    """Quién pide el código de borrado."""

    user_id: str


class RequestDeletionCodeResponseDTO(BaseModel):
    """El código va por correo; aquí solo el aviso."""

    message: str
