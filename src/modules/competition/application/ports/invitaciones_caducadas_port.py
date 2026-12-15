"""
Puerto: las invitaciones que caducan solas, ya avisadas al móvil (ADR-063).

Una invitación sin responder cuenta en el número del icono hasta su `expires_at`; a esa
hora deja de contar sin que nada se escriba, y el número de su invitado se queda alto.
La tarea de las aperturas lo avisa en silencio, una vez por caducidad: la apunta aquí, en
la misma transacción que encola los avisos.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from src.modules.user.domain.value_objects.user_id import UserId


@dataclass(frozen=True)
class InvitadoQueCaduca:
    """A quién iba una invitación que acaba de caducar: su cuenta, o solo su correo."""

    user_id: UserId | None
    # Nulo en una personal (ADR-067)
    email: str | None


class IInvitacionesCaducadas(ABC):
    """Las invitaciones pendientes que caducaron y la marca de cada caducidad avisada."""

    @abstractmethod
    async def marca_las_caducadas(
        self, desde: datetime, hasta: datetime, ahora: datetime, limite: int
    ) -> list[InvitadoQueCaduca]:
        """
        Apunta como avisadas las pendientes con `expires_at` en (`desde`, `hasta`] (UTC,
        sin zona) que no lo estaban, `limite` como mucho, y devuelve sus invitados. Una ya
        apuntada (otra vuelta, otro proceso) no vuelve: no se avisa otra vez. Si una
        invitación vuelve a tener plazo (sale de la espera), su nueva caducidad es otra.
        """

    @abstractmethod
    async def purga(self, antes: datetime) -> int:
        """Borra las marcas apuntadas antes de `antes`. Cuántas."""
