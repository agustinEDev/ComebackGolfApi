"""
Password History Repository Interface - Domain Layer

Define el contrato para la persistencia de historial de contraseñas.
"""

from abc import ABC, abstractmethod
from datetime import datetime

from ..entities.password_history import PasswordHistory
from ..value_objects.user_id import UserId


class PasswordHistoryRepositoryInterface(ABC):
    """
    Interfaz para el repositorio de historial de contraseñas.

    Define las operaciones necesarias para guardar, consultar y limpiar
    el historial de contraseñas de los usuarios.

    Security (OWASP A07):
        - Limita búsqueda a últimas N contraseñas (default: 5)
        - Soporta limpieza automática de registros antiguos (>1 año)
        - Previene reutilización de contraseñas recientes

    Principios seguidos:
        - Dependency Inversion: El dominio define el contrato
        - Single Responsibility: Solo operaciones de historial de contraseñas
        - Interface Segregation: Métodos específicos y cohesivos
    """

    @abstractmethod
    async def save(self, password_history: PasswordHistory) -> None:
        """
        Guarda un registro de historial de contraseñas.

        Args:
            password_history: El registro a guardar
        """
        pass

    @abstractmethod
    async def find_recent_by_user(self, user_id: UserId, limit: int = 5) -> list[PasswordHistory]:
        """
        Obtiene los N registros más recientes de un usuario.

        Args:
            user_id: ID del usuario
            limit: Número máximo de registros a retornar (default: 5)

        Returns:
            list[PasswordHistory]: Lista ordenada por created_at DESC (más reciente primero)

        Example:
            >>> recent = await repo.find_recent_by_user(user_id, limit=5)
            >>> len(recent) <= 5
            True
        """
        pass

    @abstractmethod
    async def purge_older_than(self, user_id: UserId, before: datetime, keep_recent: int) -> int:
        """
        Borra las entradas de esa cuenta anteriores a `before`, salvo las `keep_recent`
        más recientes, que siguen haciendo falta para no repetir contraseña.

        Args:
            user_id: La cuenta; nunca toca el historial de otra
            before: Las anteriores a este instante se borran
            keep_recent: Cuántas de las más recientes se quedan aunque sean viejas

        Returns:
            Cuántas se borraron
        """
