"""
Un compartido (ADR-068): la instantánea de una clasificación, con su tema y su idioma.

Del enlace solo se guarda la huella (SHA-256 en hexadecimal): quien lee la base no saca
ningún enlace. No se edita: si el destino desaparece, se vacía la instantánea y queda la
fecha; la página y la tarjeta pasan a la genérica.
"""

import re
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from src.modules.share.domain.value_objects.instantanea import (
    Instantanea,
    PartidoRyder,
    TablaDeStrokePlay,
    TarjetaDelJugador,
)
from src.modules.share.domain.value_objects.share_id import ShareId
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.user_id import UserId

_HUELLA = re.compile(r"[0-9a-f]{64}")


class InvalidShareError(ValueError):
    """Un compartido que no se puede construir así."""


class Share:
    """
    La instantánea y lo necesario para pintarla y saber de dónde salió.

    `player_ids` va alineado con los nombres de la instantánea (las filas de una tabla; los
    jugadores de un partido, primero los del lado A; el o los de una tarjeta): None donde no
    hay cuenta, o donde la cuenta se borró. Así, al borrar una cuenta, se cambia su nombre y solo el suyo.
    """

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
        player_ids: tuple[UserId | None, ...],
        created_at: datetime,
        gone_at: datetime | None = None,
        subject_id: UUID | None = None,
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
        # De quién es la tarjeta (su cuenta, o su participante en una partida rápida)
        self.subject_id = subject_id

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
        player_ids: tuple[UserId | None, ...],
        ahora: datetime,
        subject_id: UUID | None = None,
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
            subject_id=subject_id,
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

    def anonimiza(self, cuenta: UserId, nombre: str) -> None:
        """
        Cambia el nombre de esa cuenta por `nombre` donde salga y la quita de `player_ids`
        (ADR-059: borrar es anonimizar). Si no sale, o ya está vacío, nada.
        """
        sitios = {i for i, c in enumerate(self.player_ids) if c == cuenta}
        if not sitios or self.instantanea is None:
            return
        contenido = self.instantanea.contenido
        if isinstance(contenido, TablaDeStrokePlay):
            filas = tuple(
                replace(f, nombre=nombre) if i in sitios else f
                for i, f in enumerate(contenido.filas)
            )
            contenido = replace(contenido, filas=filas)
        elif isinstance(contenido, TarjetaDelJugador):
            contenido = replace(
                contenido,
                nombres=tuple(
                    nombre if i in sitios else n for i, n in enumerate(contenido.nombres)
                ),
            )
        elif isinstance(contenido, PartidoRyder):
            nombres = [
                nombre if i in sitios else n
                for i, n in enumerate((*contenido.jugadores_a, *contenido.jugadores_b))
            ]
            corte = len(contenido.jugadores_a)
            contenido = replace(
                contenido, jugadores_a=tuple(nombres[:corte]), jugadores_b=tuple(nombres[corte:])
            )
        self.instantanea = replace(self.instantanea, contenido=contenido)
        self.player_ids = tuple(None if i in sitios else c for i, c in enumerate(self.player_ids))
