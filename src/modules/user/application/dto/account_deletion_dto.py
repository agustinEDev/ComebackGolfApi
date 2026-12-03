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
from src.modules.user.domain.value_objects.account_blocker import AccountBlocker
from src.modules.user.domain.value_objects.codigo_de_borrado import CIFRAS_DEL_CODIGO
from src.shared.application.validation import FieldLimits

PATRON_DEL_CODIGO = rf"^[0-9]{{{CIFRAS_DEL_CODIGO}}}$"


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
    Qué ha pasado: `deleted` (borrada ya: anonimizada como «Jugador eliminado», 2 dic 2026).
    """

    result: Literal["deleted"]


class AccountBlockerDTO(BaseModel):
    """Una cosa que impide borrar la cuenta todavía, en la respuesta 409 (2 dic 2026)."""

    type: Literal["competition", "quick_match"] = Field(
        description="En qué está: un torneo o una partida rápida."
    )
    id: str = Field(description="El id del torneo o de la partida.")
    name: str = Field(
        description=(
            "El nombre del torneo o, en una partida rápida, cuándo se juega: fecha y hora "
            "ISO 8601 con zona (UTC), para pintarla en la hora de quien mira."
        )
    )
    role: Literal[
        "enrolled",
        "requested",
        "invited",
        "organizer",
        "captain",
        "vice_captain",
        "paired",
        "creator",
        "player",
    ] = Field(description="Su papel en ello.")

    @classmethod
    def de(cls, blocker: AccountBlocker) -> "AccountBlockerDTO":
        """Del Value Object del dominio."""
        return cls.model_validate(
            {
                "type": blocker.type.value,
                "id": blocker.id,
                "name": blocker.name,
                "role": blocker.role.value,
            }
        )


class AccountInActiveCompetitionResponseDTO(BaseModel):
    """El cuerpo del 409 ACCOUNT_IN_ACTIVE_COMPETITION: qué la retiene."""

    detail: str
    error_code: Literal["ACCOUNT_IN_ACTIVE_COMPETITION"]
    blocking: list[AccountBlockerDTO]


class RequestDeletionCodeRequestDTO(BaseModel):
    """Quién pide el código de borrado."""

    user_id: str


class RequestDeletionCodeResponseDTO(BaseModel):
    """El código va por correo; aquí solo el aviso."""

    message: str
