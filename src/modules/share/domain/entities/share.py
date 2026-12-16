"""
Un compartido (ADR-068): la instantánea de una clasificación, con su tema y su idioma.

Del enlace solo se guarda la huella (SHA-256 en hexadecimal): quien lee la base no saca
ningún enlace. No se edita: si el destino desaparece, se vacía la instantánea y queda la
fecha; la página y la tarjeta pasan a la genérica.
"""

import re
from datetime import datetime
from uuid import UUID

from src.modules.share.domain.value_objects.instantanea import Instantanea
from src.modules.share.domain.value_objects.share_id import ShareId
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.user_id import UserId

_HUELLA = re.compile(r"[0-9a-f]{64}")


class InvalidShareError(ValueError):
    """Un compartido que no se puede construir así."""


class Share:
    """La instantánea y lo necesario para pintarla y saber de dónde salió."""

    def __init__(
        self,
        id: ShareId,
        huella: str,
        kind: ShareKind,
        scope: ShareScope,
        target_id: UUID,
        shared_by: UserId,
        theme: Theme,
        idioma: Language,
        zona: str,
        instantanea: Instantanea | None,
        player_ids: tuple[UserId, ...],
        created_at: datetime,
        gone_at: datetime | None = None,
    ):
        if not _HUELLA.fullmatch(huella):
            raise InvalidShareError("The fingerprint must be a lowercase hex SHA-256.")
        self.id = id
        self.huella = huella
        self.kind = kind
        self.scope = scope
        self.target_id = target_id
        self.shared_by = shared_by
        self.theme = theme
        self.idioma = idioma
        self.zona = zona
        self.instantanea = instantanea
        self.player_ids = tuple(player_ids)
        self.created_at = created_at
        self.gone_at = gone_at

    @classmethod
    def crear(
        cls,
        *,
        huella: str,
        kind: ShareKind,
        scope: ShareScope,
        target_id: UUID,
        shared_by: UserId,
        theme: Theme,
        idioma: Language,
        zona: str,
        instantanea: Instantanea,
        player_ids: tuple[UserId, ...],
        ahora: datetime,
    ) -> "Share":
        """Uno nuevo, con destino."""
        return cls(
            ShareId.generate(),
            huella,
            kind,
            scope,
            target_id,
            shared_by,
            theme,
            idioma,
            zona,
            instantanea,
            player_ids,
            ahora,
        )

    @property
    def sin_destino(self) -> bool:
        """Si lo compartido ya no existe."""
        return self.gone_at is not None

    def marcar_sin_destino(self, ahora: datetime) -> None:
        """Vacía la instantánea (los nombres, los puntos) y guarda cuándo; una vez."""
        if self.gone_at is not None:
            return
        self.instantanea = None
        self.player_ids = ()
        self.gone_at = ahora
