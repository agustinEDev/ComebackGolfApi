"""Value Object: identificador de una denuncia de un jugador."""

import uuid
from dataclasses import dataclass


class InvalidPlayerReportIdError(Exception):
    """El identificador de denuncia no es valido."""


@dataclass(frozen=True)
class PlayerReportId:
    """Identificador unico de una denuncia."""

    value: uuid.UUID

    def __init__(self, value: uuid.UUID | str):
        if isinstance(value, uuid.UUID):
            val = value
        elif isinstance(value, str):
            try:
                val = uuid.UUID(value)
            except ValueError as error:
                raise InvalidPlayerReportIdError(f"'{value}' no es un UUID valido") from error
        else:
            raise InvalidPlayerReportIdError(
                f"Se esperaba un UUID o un string, se recibio {type(value)}"
            )

        object.__setattr__(self, "value", val)

    @classmethod
    def generate(cls) -> "PlayerReportId":
        return cls(uuid.uuid4())

    def __str__(self) -> str:
        return str(self.value)
