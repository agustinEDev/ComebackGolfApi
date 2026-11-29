"""
In-Memory Password History Repository para testing.

Implementación en memoria del repositorio de historial de contraseñas.
"""

from datetime import datetime

from src.modules.user.domain.entities.password_history import PasswordHistory
from src.modules.user.domain.repositories.password_history_repository_interface import (
    PasswordHistoryRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class InMemoryPasswordHistoryRepository(PasswordHistoryRepositoryInterface):
    """
    Implementación en memoria del repositorio de Password History para tests.
    """

    def __init__(self):
        """Inicializa el repositorio con un diccionario vacío."""
        self._history: dict[str, PasswordHistory] = {}

    async def save(self, password_history: PasswordHistory) -> None:
        """
        Guarda un registro de historial en memoria.

        Args:
            password_history: Registro a guardar
        """
        self._history[str(password_history.id.value)] = password_history

    async def find_recent_by_user(self, user_id: UserId, limit: int = 5) -> list[PasswordHistory]:
        """
        Obtiene los N registros más recientes de un usuario.

        Args:
            user_id: ID del usuario
            limit: Número máximo de registros

        Returns:
            Lista ordenada por created_at DESC (más reciente primero)
        """
        # Filtrar por user_id
        user_history = [h for h in self._history.values() if h.user_id == user_id]

        # Ordenar por created_at DESC (más reciente primero)
        user_history.sort(key=lambda h: (h.created_at, str(h.id.value)), reverse=True)

        # Limitar a N registros
        return user_history[:limit]

    async def purge_older_than(self, user_id: UserId, before: datetime, keep_recent: int) -> int:
        """Las de esa cuenta anteriores a `before`, salvo las `keep_recent` más recientes."""
        recientes = {h.id for h in await self.find_recent_by_user(user_id, limit=keep_recent)}
        sobran = [
            clave
            for clave, h in self._history.items()
            if h.user_id == user_id and h.created_at < before and h.id not in recientes
        ]
        for clave in sobran:
            del self._history[clave]
        return len(sobran)
