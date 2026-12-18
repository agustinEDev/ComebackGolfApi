"""ShareId: el identificador de un compartido (ADR-069)."""

import uuid
from dataclasses import dataclass


class InvalidShareIdError(ValueError):
    """Un id de compartido que no es un UUID."""


@dataclass(frozen=True)
class ShareId:
    """Un UUID, siempre válido e inmutable."""

    value: uuid.UUID

    def __init__(self, value: uuid.UUID | str):
        if isinstance(value, uuid.UUID):
            val = value
        elif isinstance(value, str):
            try:
                val = uuid.UUID(value)
            except ValueError as e:
                raise InvalidShareIdError("not a valid UUID") from e
        else:
            raise InvalidShareIdError(f"expected a UUID or a string, got {type(value).__name__}")
        object.__setattr__(self, "value", val)

    @classmethod
    def generate(cls) -> "ShareId":
        """Uno nuevo, aleatorio."""
        return cls(uuid.uuid4())

    def __str__(self) -> str:
        return str(self.value)

    def __hash__(self) -> int:
        return hash(self.value)

    def __lt__(self, other: object) -> bool:
        """Por su UUID: SQLAlchemy ordena por la clave al guardar varios a la vez."""
        if not isinstance(other, ShareId):
            return NotImplemented
        return self.value < other.value
