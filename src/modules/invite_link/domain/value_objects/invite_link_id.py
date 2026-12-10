"""InviteLinkId: el identificador de un enlace de invitación (ADR-066)."""

import uuid
from dataclasses import dataclass


class InvalidInviteLinkIdError(ValueError):
    """Un id de enlace que no es un UUID."""


@dataclass(frozen=True)
class InviteLinkId:
    """Un UUID, siempre válido e inmutable."""

    value: uuid.UUID

    def __init__(self, value: uuid.UUID | str):
        if isinstance(value, uuid.UUID):
            val = value
        elif isinstance(value, str):
            try:
                val = uuid.UUID(value)
            except ValueError as e:
                raise InvalidInviteLinkIdError("not a valid UUID") from e
        else:
            raise InvalidInviteLinkIdError(
                f"expected a UUID or a string, got {type(value).__name__}"
            )
        object.__setattr__(self, "value", val)

    @classmethod
    def generate(cls) -> "InviteLinkId":
        """Uno nuevo, aleatorio."""
        return cls(uuid.uuid4())

    def __str__(self) -> str:
        return str(self.value)

    def __hash__(self) -> int:
        return hash(self.value)
