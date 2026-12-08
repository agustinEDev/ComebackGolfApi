"""
Friendship Repository Interface - Domain Layer.

Define el contrato para la persistencia de amistades siguiendo Clean Architecture.
"""

from abc import ABC, abstractmethod
from collections.abc import Collection

from src.modules.user.domain.value_objects.user_id import UserId

from ..entities.friendship import Friendship
from ..value_objects.friendship_id import FriendshipId


class FriendshipRepositoryInterface(ABC):
    """
    Interfaz para el repositorio de amistades.

    Define las operaciones CRUD y consultas especificas del dominio Social.
    """

    @abstractmethod
    async def add(self, friendship: Friendship) -> None:
        """Agrega una nueva relacion de amistad al repositorio."""
        pass

    @abstractmethod
    async def update(self, friendship: Friendship) -> None:
        """Actualiza una relacion de amistad existente en el repositorio."""
        pass

    @abstractmethod
    async def remove(self, friendship: Friendship) -> None:
        """Elimina definitivamente una relacion de amistad (unfriend / unblock)."""
        pass

    @abstractmethod
    async def find_by_id(self, friendship_id: FriendshipId) -> Friendship | None:
        """Busca una relacion de amistad por su ID unico."""
        pass

    @abstractmethod
    async def find_by_id_for_update(self, friendship_id: FriendshipId) -> Friendship | None:
        """
        Como `find_by_id`, con la fila bloqueada hasta el final de la transacción
        (SB-02): bloquear y desbloquear a la vez la misma pareja van en fila.
        """

    @abstractmethod
    async def find_by_pair_for_update(
        self, user_id_a: UserId, user_id_b: UserId
    ) -> Friendship | None:
        """Como `find_by_pair`, con la fila bloqueada hasta el final de la transacción (SB-02)."""

    @abstractmethod
    async def find_by_pair(self, user_id_a: UserId, user_id_b: UserId) -> Friendship | None:
        """
        Busca la relacion de amistad (en cualquier estado) entre dos usuarios,
        independientemente de quien sea requester/addressee.
        """
        pass

    @abstractmethod
    async def list_friends(
        self, user_id: UserId, limit: int = 20, offset: int = 0
    ) -> list[Friendship]:
        """Lista las relaciones ACCEPTED en las que participa el usuario."""
        pass

    @abstractmethod
    async def list_pending_received(
        self, user_id: UserId, limit: int = 20, offset: int = 0
    ) -> list[Friendship]:
        """Lista las solicitudes PENDING recibidas por el usuario (es el addressee)."""
        pass

    @abstractmethod
    async def list_pending_sent(
        self, user_id: UserId, limit: int = 20, offset: int = 0
    ) -> list[Friendship]:
        """Lista las solicitudes PENDING enviadas por el usuario (es el requester)."""
        pass

    @abstractmethod
    async def count_friends(self, user_id: UserId) -> int:
        """Cuenta las relaciones ACCEPTED en las que participa el usuario."""
        pass

    @abstractmethod
    async def count_pending_received(self, user_id: UserId) -> int:
        """Cuenta las solicitudes PENDING recibidas por el usuario."""
        pass

    @abstractmethod
    async def count_pending_sent(self, user_id: UserId) -> int:
        """Cuenta las solicitudes PENDING enviadas por el usuario."""
        pass

    @abstractmethod
    async def are_friends(self, user_id_a: UserId, user_id_b: UserId) -> bool:
        """Verifica si dos usuarios tienen una amistad en estado ACCEPTED."""
        pass

    @abstractmethod
    async def find_friend_ids_of_many(
        self, user_ids: Collection[UserId]
    ) -> dict[UserId, list[UserId]]:
        """
        Los amigos aceptados de cada uno de esos usuarios, en una sola consulta (los
        avisos al móvil de una publicación con muchos autores, ADR-063). Quien no tiene
        amigos no está.
        """
        pass

    @abstractmethod
    async def find_friend_ids(self, user_id: UserId) -> list[UserId]:
        """
        Los ids de todos los amigos aceptados, sin paginar.

        El feed los necesita todos a la vez para preguntar por sus eventos en
        una sola consulta, asi que aqui no cabe la paginacion de `list_friends`:
        con media lista de amigos, el feed se dejaria fuera a la otra media.

        Devuelve solo los ids y no las relaciones porque es lo unico que el feed
        usa; traer las entidades enteras seria cargar dos ids, dos fechas y un
        estado por amigo para tirarlos acto seguido.
        """
        pass

    @abstractmethod
    async def find_blocker_ids(self, user_id: UserId) -> list[UserId]:
        """
        Quienes bloquearon a `user_id`, solo en ese sentido (F-09): para ellos
        no existe. A quienes bloqueó él no los incluye, tampoco si le bloquearon
        antes: con los dos bloqueos ninguno desaparece para el otro (SB-02).
        """

    @abstractmethod
    async def find_blocked_ids(self, user_id: UserId) -> list[UserId]:
        """
        Con quien hay un bloqueo, lo pusiera quien lo pusiera, en una sola
        consulta. El feed no nombra a nadie con quien haya uno.
        """
