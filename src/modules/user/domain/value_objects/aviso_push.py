"""
Un aviso al móvil por encolar (ADR-063): a quién, de qué tipo, por qué y con qué datos.

- **ALERT**: suena y se ve, con su texto en el idioma del usuario y la ruta interna que
  abre. El texto no se guarda: se redacta al enviar, con su motivo y sus datos.
- **BADGE**: silencioso, solo el número del icono, que se calcula al enviar. No lleva
  actor: solo refresca el número de su destinatario, que ya no cuenta lo de quien bloqueó.

Una alerta dice de dónde sale (`source`: el evento de Actividad o la solicitud de amistad):
al enviarla se mira que siga ahí y que no haya un bloqueo; si no, ya no suena.

Los datos son solo los que el texto y la ruta necesitan, de una lista cerrada: nunca un
hándicap, un correo ni el motivo de una denuncia. El nombre de quien lo causa tampoco va:
sale de su cuenta al enviar (`actor_id`), que es además el que se mira contra los
bloqueos.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum
from types import MappingProxyType

from .user_id import UserId


class PushKind(StrEnum):
    """Con sonido y texto, o solo el número."""

    ALERT = "ALERT"
    BADGE = "BADGE"


class PushReason(StrEnum):
    """
    Por qué suena un aviso (tabla del dueño del 4 dic 2026). Los de Actividad se llaman
    como su tipo de evento; la solicitud de amistad no es de Actividad.
    """

    INVITED_TO_TOURNAMENT = "INVITED_TO_TOURNAMENT"
    INVITATION_ACCEPTABLE_AGAIN = "INVITATION_ACCEPTABLE_AGAIN"
    ENROLLMENT_APPROVED = "ENROLLMENT_APPROVED"
    ENROLLMENT_REJECTED = "ENROLLMENT_REJECTED"
    ENROLLMENT_REQUEST_CLOSED = "ENROLLMENT_REQUEST_CLOSED"
    ENROLLMENT_REMOVED = "ENROLLMENT_REMOVED"
    ENROLLMENT_CONFIRMED = "ENROLLMENT_CONFIRMED"
    PLACE_FROM_WAITING_LIST = "PLACE_FROM_WAITING_LIST"
    ENROLLMENT_NO_PLACE = "ENROLLMENT_NO_PLACE"
    TEE_TIME_ASSIGNED = "TEE_TIME_ASSIGNED"
    TEE_WINDOW_REMOVED = "TEE_WINDOW_REMOVED"
    TOURNAMENT_MATCH_RESULT = "TOURNAMENT_MATCH_RESULT"
    TOURNAMENT_FINAL_STANDING = "TOURNAMENT_FINAL_STANDING"
    QUICK_MATCH_FINISHED = "QUICK_MATCH_FINISHED"
    FRIEND_REQUEST = "FRIEND_REQUEST"
    PLAYER_JOINED = "PLAYER_JOINED"
    ENROLLMENTS_CLOSED = "ENROLLMENTS_CLOSED"
    ENROLLMENT_CLOSE_BLOCKED = "ENROLLMENT_CLOSE_BLOCKED"
    HANDICAPS_NOT_UPDATED = "HANDICAPS_NOT_UPDATED"
    RFEG_HANDICAP_NOT_FOUND = "RFEG_HANDICAP_NOT_FOUND"
    TEAMS_UNDONE_BY_ENTRY = "TEAMS_UNDONE_BY_ENTRY"
    QUICK_MATCH_REOPENED = "QUICK_MATCH_REOPENED"
    INVITE_LINK_JOINED = "INVITE_LINK_JOINED"
    INVITE_LINK_SLOT_CLAIMED = "INVITE_LINK_SLOT_CLAIMED"
    INVITE_LINK_ENTRY_REQUESTED = "INVITE_LINK_ENTRY_REQUESTED"


# Lo único que puede llevar un aviso: lo que su texto y su ruta necesitan. Una lista
# cerrada para que un dato personal (un hándicap, un correo) no se cuele nunca
CLAVES_PERMITIDAS = frozenset(
    {
        "competition_id",
        "competition_name",
        "round_date",
        "tee_time",
        "changed",
        "match_id",
        "quick_match_id",
        "outcome",
        "score",
        "position",
        "total_players",
        "count",
        # El nombre del campo de una partida rápida (API #146): público
        "course_name",
    }
)
MAX_LONGITUD_DE_UN_DATO = 200

# Una solicitud de amistad suena una vez al día como mucho por pareja (anti acoso): las
# que llegan después, solo el número
VENTANA_DE_LAS_SOLICITUDES = timedelta(hours=24)

# Una partida rápida reabierta o terminada suena una vez al día como mucho por
# (destinatario, partida, motivo) (API #146, decisión 3 del dueño): reabrir y terminar en
# bucle no puede convertirse en acoso. Las que llegan después, solo el número
UNA_AL_DIA_POR_PARTIDA = frozenset(
    {PushReason.QUICK_MATCH_REOPENED, PushReason.QUICK_MATCH_FINISHED}
)
VENTANA_DE_LAS_PARTIDAS = timedelta(hours=24)

# Los que se agrupan por su destino (la competición o, quien entra por el enlace, también
# la partida rápida): el primero sale ya; los que llegan en los 10 minutos siguientes,
# juntos («3 jugadores se han apuntado», «Juan y 3 más», ADR-066)
SE_AGRUPAN = frozenset(
    {
        PushReason.PLAYER_JOINED,
        PushReason.INVITE_LINK_JOINED,
        # «Juan y 2 más han ocupado sus huecos» (ADR-066)
        PushReason.INVITE_LINK_SLOT_CLAIMED,
        # «Juan y 2 más piden entrar» (ADR-066), por el torneo
        PushReason.INVITE_LINK_ENTRY_REQUESTED,
    }
)


class PushSource(StrEnum):
    """De dónde sale una alerta, para mirar al enviarla que siga ahí."""

    ACTIVITY_EVENT = "ACTIVITY_EVENT"
    FRIEND_REQUEST = "FRIEND_REQUEST"


class AvisoPushInvalidoError(ValueError):
    """Un aviso con datos que no puede llevar."""


@dataclass(frozen=True)
class AvisoPush:
    """Un aviso para un usuario. Se crea con `alerta` o con `numero`."""

    user_id: UserId
    kind: PushKind
    reason: PushReason | None = None
    params: Mapping[str, str] = field(default_factory=dict)
    actor_id: UserId | None = None
    source_kind: PushSource | None = None
    source_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.user_id, UserId):
            raise AvisoPushInvalidoError("user_id must be a UserId")
        if (self.kind is PushKind.ALERT) != (self.reason is not None):
            raise AvisoPushInvalidoError("an ALERT has a reason and a BADGE has none")
        if self.kind is PushKind.BADGE and (
            self.params or self.actor_id is not None or self.source_kind is not None
        ):
            raise AvisoPushInvalidoError("a BADGE carries no params, actor nor source")
        if (self.source_kind is None) != (self.source_id is None):
            raise AvisoPushInvalidoError("a source has a kind and an id")
        ajenas = set(self.params) - CLAVES_PERMITIDAS
        if ajenas:
            raise AvisoPushInvalidoError(f"params not allowed: {sorted(ajenas)}")
        for valor in self.params.values():
            if not isinstance(valor, str) or len(valor) > MAX_LONGITUD_DE_UN_DATO:
                raise AvisoPushInvalidoError("params are short strings")
        if self.actor_id == self.user_id:
            # Uno no se bloquea a sí mismo: sin actor, no hay nada que mirar
            object.__setattr__(self, "actor_id", None)
        object.__setattr__(self, "params", MappingProxyType(dict(self.params)))

    @classmethod
    def alerta(
        cls,
        user_id: UserId,
        reason: PushReason,
        params: Mapping[str, object | None] | None = None,
        actor_id: UserId | None = None,
        source: tuple[PushSource, str] | None = None,
    ) -> "AvisoPush":
        """Una alerta; los datos vacíos (None) no se guardan y los demás, como texto."""
        limpios = {
            k: ("1" if v else "0") if isinstance(v, bool) else str(v)
            for k, v in (params or {}).items()
            if v is not None and v != ""
        }
        kind, id_ = source if source else (None, None)
        return cls(user_id, PushKind.ALERT, reason, limpios, actor_id, kind, id_)

    @classmethod
    def numero(cls, user_id: UserId) -> "AvisoPush":
        """Solo el número del icono, que se calcula al enviar."""
        return cls(user_id, PushKind.BADGE)

    @property
    def clave_por_partida(self) -> tuple[UserId, str, "PushReason"] | None:
        """(destinatario, partida, motivo) de los que suenan una vez al día por partida."""
        partida = self.params.get("quick_match_id")
        if self.reason in UNA_AL_DIA_POR_PARTIDA and partida:
            return (self.user_id, partida, self.reason)
        return None

    @property
    def group_key(self) -> str | None:
        """La clave con la que se agrupa (por su destino), o None si va solo."""
        destino = self.params.get("competition_id") or self.params.get("quick_match_id")
        if self.reason in SE_AGRUPAN and destino:
            return f"{self.reason}:{destino}"
        return None
