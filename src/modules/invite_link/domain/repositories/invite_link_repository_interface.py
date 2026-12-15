"""El repositorio de los enlaces de invitación (ADR-066)."""

from abc import ABC, abstractmethod
from datetime import datetime
from uuid import UUID

from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.user.domain.value_objects.user_id import UserId


class InviteLinkRepositoryInterface(ABC):
    """Guarda y lee enlaces. Toda la persistencia es async."""

    @abstractmethod
    async def find_by_id(self, link_id: InviteLinkId) -> InviteLink | None:
        """El enlace, vivo o anulado; None si no existe."""

    @abstractmethod
    async def find_by_id_for_update(self, link_id: InviteLinkId) -> InviteLink | None:
        """
        El enlace con su fila bloqueada hasta el final de la transacción: anular y entrar
        (o sacar otro) se ordenan.
        """

    @abstractmethod
    async def find_by_id_for_share(self, link_id: InviteLinkId) -> InviteLink | None:
        """
        El enlace con su fila bloqueada para leer hasta el final de la transacción: dos
        entradas a la vez no se esperan entre sí, pero anular o sacar otro (que la
        bloquean para escribir) esperan a que terminen, y al revés.
        """

    @abstractmethod
    async def find_live_for_target(
        self, target_kind: InviteTargetKind, target_id: UUID, personal_for: UUID | None = None
    ) -> InviteLink | None:
        """
        El enlace de grupo vivo de ese destino, si lo hay (como mucho uno); con
        `personal_for`, el personal vivo de ese hueco (ADR-067). Una partida rápida no tiene
        de grupo: sin `personal_for`, None (aunque lo dejara una versión anterior).
        """

    @abstractmethod
    async def last_for_target(
        self, target_kind: InviteTargetKind, target_id: UUID
    ) -> InviteLink | None:
        """El último enlace de grupo de ese destino (vivo o anulado), si tuvo alguno."""

    @abstractmethod
    async def lock_target(self, target_kind: InviteTargetKind, target_id: UUID) -> None:
        """
        Bloquea el destino hasta el final de la transacción: crear y sacar otro de un mismo
        destino se hacen de uno en uno, y cada uno lee el enlace vivo de después del otro.
        """

    @abstractmethod
    async def add_unless_one_is_live(self, link: InviteLink) -> InviteLink:
        """
        Guarda `link` si su destino (o su hueco, si es personal) no tiene ya uno vivo; si lo
        tiene (dos peticiones a la vez), no guarda nada y devuelve el vivo. Así nunca hay dos.
        """

    @abstractmethod
    async def count_created_by_since(self, user_id: UserId, since: datetime) -> int:
        """Cuántos enlaces creó ese usuario desde `since`, vivos o anulados."""

    @abstractmethod
    async def update(self, link: InviteLink) -> None:
        """Guarda los cambios de un enlace (su anulación)."""
