"""El puerto de los bloqueos con el organizador de un torneo (ADR-066)."""

from abc import ABC, abstractmethod

from src.modules.user.domain.value_objects.user_id import UserId


class IBloqueosConElOrganizador(ABC):
    """
    Con quién tiene un bloqueo el organizador, lo pusiera quien lo pusiera.

    Se pregunta dentro de la transacción abierta, con el torneo ya bloqueado: quien la
    implementa no abre ni cierra su unidad de trabajo.
    """

    @abstractmethod
    async def bloqueados_con(self, organizador: UserId) -> set[UserId]:
        """Los usuarios con un bloqueo con `organizador`, en cualquier sentido."""
