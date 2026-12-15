"""
El enlace de invitación que se comparte por WhatsApp (ADR-066, ADR-067).

De grupo: uno vivo por torneo, del creador. Personal (`personal_for`): uno vivo por hueco
de una partida rápida, de un solo uso (`used_at`, `used_by`). La partida rápida ya no
tiene enlace de grupo: uno de antes no está vivo. En la tabla, uno personal guarda su hueco
en `target_id` y su partida en `parent_target_id`: el índice único de siempre (uno vivo por
`target_id`) vale para los dos, y la versión anterior sigue funcionando durante el
despliegue (ADR-067). No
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
        requires_approval: bool = False,
        personal_for: UUID | None = None,
        used_at: datetime | None = None,
        used_by: UserId | None = None,
    ):
        self._id = id
        self._target_kind = target_kind
        # Uno personal: su hueco en `_target_id` y su destino en `_parent_target_id`
        self._target_id = target_id if personal_for is None else personal_for
        self._parent_target_id = None if personal_for is None else target_id
        self._created_by = created_by
        self._created_at = created_at
        self._revoked_at = revoked_at
        # El organizador aprueba cada entrada de un torneo (ADR-066)
        self._requires_approval = requires_approval
        # El primero que entra con uno personal lo gasta
        self._used_at = used_at
        self._used_by = used_by

    @classmethod
    def create(
        cls,
        target_kind: InviteTargetKind,
        target_id: UUID,
        created_by: UserId,
        now: datetime,
        requires_approval: bool = False,
        personal_for: UUID | None = None,
    ) -> "InviteLink":
        """
        Un enlace nuevo, vivo; sacar otro le pasa si pide aprobar cada entrada. Con
        `personal_for`, el personal de ese hueco (ADR-067).
        """
        return cls(
            InviteLinkId.generate(),
            target_kind,
            target_id,
            created_by,
            now,
            requires_approval=requires_approval,
            personal_for=personal_for,
        )

    @property
    def id(self) -> InviteLinkId:
        return self._id

    @property
    def target_kind(self) -> InviteTargetKind:
        return self._target_kind

    @property
    def target_id(self) -> UUID:
        """El destino: el torneo o la partida (también en uno personal)."""
        return self._parent_target_id if self._parent_target_id is not None else self._target_id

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
    def requires_approval(self) -> bool:
        """Si quien entra con él solo pide entrar y el organizador aprueba (ADR-066)."""
        return self._requires_approval

    def set_requires_approval(self, requires_approval: bool) -> None:
        """Enciende o apaga la aprobación de cada entrada; no toca las ya pedidas."""
        self._requires_approval = requires_approval

    @property
    def personal_for(self) -> UUID | None:
        """El hueco para el que es (ADR-067); None en uno de grupo."""
        return self._target_id if self._parent_target_id is not None else None

    @property
    def is_personal(self) -> bool:
        return self._parent_target_id is not None

    @property
    def used_at(self) -> datetime | None:
        return self._used_at

    @property
    def used_by(self) -> UserId | None:
        return self._used_by

    @property
    def is_used(self) -> bool:
        """Si ya entró alguien con él (solo uno personal se gasta)."""
        return self._used_at is not None

    def mark_used(self, user_id: UserId, now: datetime) -> None:
        """Lo gasta quien entra; el primero se queda (ADR-067)."""
        if self._used_at is None:
            self._used_at = now
            self._used_by = user_id

    @property
    def is_live(self) -> bool:
        """
        Si todavía deja entrar (mientras el destino siga abierto). Uno de grupo de una
        partida rápida ya no (ADR-067): los de antes se anularon al quitarlos.
        """
        de_grupo_de_partida = (
            not self.is_personal and self._target_kind is InviteTargetKind.QUICK_MATCH
        )
        return self._revoked_at is None and not de_grupo_de_partida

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
