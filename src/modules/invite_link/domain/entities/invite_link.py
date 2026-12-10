"""
El enlace de invitación que se comparte por WhatsApp (ADR-066).

Uno vivo por destino (un torneo o una partida rápida), del creador del destino. No
guarda nada secreto: el token se calcula con la clave del servidor a partir del id, así
que el creador puede volver a ver el mismo enlace y una copia de la BD no da tokens que
funcionen. «Sacar otro» anula este y crea uno nuevo; anular es poner `revoked_at`.
"""

from datetime import datetime
from uuid import UUID

from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.user.domain.value_objects.user_id import UserId


class InviteLink:
    """Un enlace a un destino, vivo hasta que se anula."""

    def __init__(
        self,
        id: InviteLinkId,
        target_kind: InviteTargetKind,
        target_id: UUID,
        created_by: UserId,
        created_at: datetime,
        revoked_at: datetime | None = None,
    ):
        self._id = id
        self._target_kind = target_kind
        self._target_id = target_id
        self._created_by = created_by
        self._created_at = created_at
        self._revoked_at = revoked_at

    @classmethod
    def create(
        cls,
        target_kind: InviteTargetKind,
        target_id: UUID,
        created_by: UserId,
        now: datetime,
    ) -> "InviteLink":
        """Un enlace nuevo, vivo."""
        return cls(InviteLinkId.generate(), target_kind, target_id, created_by, now)

    @property
    def id(self) -> InviteLinkId:
        return self._id

    @property
    def target_kind(self) -> InviteTargetKind:
        return self._target_kind

    @property
    def target_id(self) -> UUID:
        return self._target_id

    @property
    def created_by(self) -> UserId:
        return self._created_by

    @property
    def created_at(self) -> datetime:
        return self._created_at

    @property
    def revoked_at(self) -> datetime | None:
        return self._revoked_at

    @property
    def is_live(self) -> bool:
        """Si todavía deja entrar (mientras el destino siga abierto)."""
        return self._revoked_at is None

    def is_created_by(self, user_id: UserId) -> bool:
        """Si es de ese usuario."""
        return self._created_by == user_id

    def revoke(self, now: datetime) -> None:
        """Deja de valer; anular uno ya anulado no cambia su fecha."""
        if self._revoked_at is None:
            self._revoked_at = now

    def __eq__(self, other: object) -> bool:
        return isinstance(other, InviteLink) and self._id == other._id

    def __hash__(self) -> int:
        return hash(self._id)
