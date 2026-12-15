"""
Invitation Entity - Representa una invitacion a participar en una competicion.

Esta entidad gestiona el ciclo de vida de invitaciones enviadas por el creador.
"""

from datetime import datetime, timedelta

from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.services.texto_limpio import limpia_texto
from src.shared.domain.services.texto_sin_enlaces import contiene_enlace

from ..exceptions.competition_violations import (
    InvalidInvitationStatusViolation,
    InvitationExpiredViolation,
    InvitationOnHoldViolation,
)
from ..value_objects.competition_id import CompetitionId
from ..value_objects.invitation_id import InvitationId
from ..value_objects.invitation_status import InvitationStatus

INVITATION_EXPIRATION_DAYS = 7
MAX_PERSONAL_MESSAGE_LENGTH = 500
# El nombre de una invitación personal, como el de un invitado de una partida (ADR-067)
MAX_INVITEE_NAME_LENGTH = 100


class InvitationMessageWithLinkError(ValueError):
    """
    El mensaje de una invitación lleva un enlace o una dirección web (SB-05, 17 nov 2026).

    Sale en el correo que firma la app: no se deja escribir. Con su `error_code`, para
    que el front lo diga en su idioma junto al campo.
    """

    error_code = "MESSAGE_HAS_LINK"

    def __init__(self) -> None:
        super().__init__("The message cannot contain links or web addresses.")


class Invitation:
    """
    Entidad Invitation - Representa una invitacion a una competicion.

    Gestiona:
    - Envio de invitaciones por email o user_id
    - Respuesta (aceptar/rechazar)
    - Expiracion automatica (7 dias)

    Invariantes:
    - competition_id e inviter_id no pueden ser None
    - invitee_email no vacio; sin el, es personal y lleva `invitee_name` (ADR-067): viaja
      como enlace personal y se ata a quien entra con el
    - expires_at debe ser futuro respecto a created_at
    - Solo PENDING permite transiciones
    """

    def __init__(
        self,
        id: InvitationId,
        competition_id: CompetitionId,
        inviter_id: UserId,
        invitee_email: str | None,
        status: InvitationStatus,
        expires_at: datetime,
        invitee_user_id: UserId | None = None,
        personal_message: str | None = None,
        responded_at: datetime | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        sent_by_email: bool = False,
        invitee_name: str | None = None,
    ):
        if invitee_email is not None and not invitee_email.strip():
            raise ValueError("invitee_email no puede estar vacio")
        nombre = limpia_texto(invitee_name) if invitee_name else None
        if invitee_email is None and not nombre:
            raise ValueError("Una invitacion sin correo (personal) lleva el nombre del invitado")
        if nombre is not None and len(nombre) > MAX_INVITEE_NAME_LENGTH:
            raise ValueError(f"invitee_name no puede exceder {MAX_INVITEE_NAME_LENGTH} caracteres")

        if personal_message and len(personal_message) > MAX_PERSONAL_MESSAGE_LENGTH:
            raise ValueError("personal_message no puede exceder 500 caracteres")

        self._id = id
        self._competition_id = competition_id
        self._inviter_id = inviter_id
        self._invitee_email = invitee_email.strip().lower() if invitee_email else None
        # El nombre de la personal, solo para el organizador (ADR-067)
        self._invitee_name = nombre
        self._invitee_user_id = invitee_user_id
        self._status = status
        self._personal_message = personal_message
        self._expires_at = expires_at
        self._responded_at = responded_at
        self._created_at = created_at or ahora_utc_sin_zona()
        self._updated_at = updated_at or ahora_utc_sin_zona()
        # Si el organizador la mandó tecleando un correo (y no eligiendo a un usuario):
        # decide qué ve de ella (auditoría de la fase 6, B-01/B-03)
        self._sent_by_email = sent_by_email

    # ===========================================
    # FACTORY METHODS
    # ===========================================

    @classmethod
    def create(
        cls,
        id: InvitationId,
        competition_id: CompetitionId,
        inviter_id: UserId,
        invitee_email: str | None,
        invitee_user_id: UserId | None = None,
        personal_message: str | None = None,
        sent_by_email: bool = False,
        invitee_name: str | None = None,
    ) -> "Invitation":
        """
        Factory method para crear una nueva invitacion con status PENDING. Sin correo, la
        personal: solo con el nombre (ADR-067).
        """
        # Sin enlaces en el mensaje: sale en el correo que firma la app (SB-05). Solo al
        # crearla: las ya guardadas se leen tal cual
        if contiene_enlace(personal_message):
            raise InvitationMessageWithLinkError()
        now = ahora_utc_sin_zona()
        invitation = cls(
            id=id,
            competition_id=competition_id,
            inviter_id=inviter_id,
            invitee_email=invitee_email,
            invitee_user_id=invitee_user_id,
            status=InvitationStatus.PENDING,
            personal_message=personal_message,
            expires_at=now + timedelta(days=INVITATION_EXPIRATION_DAYS),
            created_at=now,
            updated_at=now,
            sent_by_email=sent_by_email,
            invitee_name=invitee_name,
        )

        return invitation

    @classmethod
    def reconstruct(
        cls,
        id: InvitationId,
        competition_id: CompetitionId,
        inviter_id: UserId,
        invitee_email: str | None,
        status: InvitationStatus,
        expires_at: datetime,
        invitee_user_id: UserId | None = None,
        personal_message: str | None = None,
        responded_at: datetime | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        sent_by_email: bool = False,
        invitee_name: str | None = None,
    ) -> "Invitation":
        """Reconstruye una invitacion desde la base de datos."""
        return cls(
            id=id,
            competition_id=competition_id,
            inviter_id=inviter_id,
            invitee_email=invitee_email,
            invitee_user_id=invitee_user_id,
            status=status,
            personal_message=personal_message,
            expires_at=expires_at,
            responded_at=responded_at,
            created_at=created_at,
            updated_at=updated_at,
            sent_by_email=sent_by_email,
            invitee_name=invitee_name,
        )

    # ===========================================
    # PROPERTIES (Encapsulacion — solo lectura)
    # ===========================================

    @property
    def id(self) -> InvitationId:
        return self._id

    @property
    def competition_id(self) -> CompetitionId:
        return self._competition_id

    @property
    def inviter_id(self) -> UserId:
        return self._inviter_id

    @property
    def invitee_email(self) -> str | None:
        """Su correo; None en una personal (ADR-067)."""
        return self._invitee_email

    @property
    def invitee_name(self) -> str | None:
        """El nombre que le puso el organizador a una personal; None en las demás."""
        return self._invitee_name

    @property
    def is_personal(self) -> bool:
        """Si es personal: sin correo, viaja como enlace personal (ADR-067)."""
        return self._invitee_email is None

    @property
    def invitee_user_id(self) -> UserId | None:
        return self._invitee_user_id

    @property
    def sent_by_email(self) -> bool:
        """Si se mandó tecleando un correo (True) o eligiendo a un usuario (False)."""
        return self._sent_by_email

    @property
    def status(self) -> InvitationStatus:
        return self._status

    @property
    def personal_message(self) -> str | None:
        return self._personal_message

    @property
    def expires_at(self) -> datetime:
        return self._expires_at

    @property
    def responded_at(self) -> datetime | None:
        return self._responded_at

    @property
    def created_at(self) -> datetime:
        return self._created_at

    @property
    def updated_at(self) -> datetime:
        return self._updated_at

    # ===========================================
    # METODOS DE CONSULTA (QUERIES)
    # ===========================================

    def is_expired(self) -> bool:
        """Verifica si la invitacion ha expirado."""
        return ahora_utc_sin_zona() >= self._expires_at

    def is_pending(self) -> bool:
        """Verifica si la invitacion esta pendiente."""
        return self._status.is_pending()

    def is_on_hold(self) -> bool:
        """Si espera a que se reabra la inscripcion (P1, 15 nov 2026)."""
        return self._status.is_on_hold()

    def is_open(self) -> bool:
        """Si sigue viva: pendiente o en espera."""
        return self._status.is_open()

    def is_for_user(self, user_id: UserId) -> bool:
        """Verifica si la invitacion es para el usuario dado (por user_id)."""
        return self._invitee_user_id is not None and self._invitee_user_id == user_id

    def is_for_email(self, email: str) -> bool:
        """Verifica si la invitacion es para el email dado."""
        # Una personal no lleva correo: None no es igual a ninguno
        return self._invitee_email == email.strip().lower()

    # ===========================================
    # METODOS DE COMANDO (CAMBIOS DE ESTADO)
    # ===========================================

    def _ata_a(self, quien: UserId | None) -> None:
        """Una enviada a un correo sin cuenta verificada queda atada a quien la responde
        (B-03: el organizador ve entonces su nombre, el de quien respondió)."""
        if self._invitee_user_id is None and quien is not None:
            self._invitee_user_id = quien

    def bind_to(self, user_id: UserId) -> None:
        """
        Ata una personal a quien entra con su enlace (ADR-067): el primero se la queda.

        Raises:
            ValueError: Si no es personal, o ya es de otra cuenta (quien la ata lo mira antes)
        """
        if not self.is_personal:
            raise ValueError("Solo una invitacion personal se ata con su enlace")
        if self._invitee_user_id is not None and self._invitee_user_id != user_id:
            raise ValueError("La invitacion personal ya es de otra cuenta")
        self._invitee_user_id = user_id
        self._updated_at = ahora_utc_sin_zona()

    def unbind_from(self, user_id: UserId) -> None:
        """
        Suelta una personal que se ató a quien no pudo entrar (inscrito ya, plazo, draft,
        equipos, sin plaza): vuelve a quedar libre para el invitado de verdad (ADR-067),
        también si entre medias caducó o se quedó sin plaza (si vuelve, no es suya). Una ya
        aceptada, o atada a otro, no se toca.
        """
        if (
            self.is_personal
            and self.is_for_user(user_id)
            and self._status is not InvitationStatus.ACCEPTED
        ):
            self._invitee_user_id = None
            self._updated_at = ahora_utc_sin_zona()

    def accept(self, respondida_por: UserId | None = None) -> None:
        """Acepta la invitacion (PENDING -> ACCEPTED). Sin invitado atado, la ata a quien
        la responde."""
        # En espera no se acepta: hay que esperar a que se reabra (P1). Esperando
        # no caduca, así que esto va antes que la caducidad
        if self.is_on_hold():
            raise InvitationOnHoldViolation()

        if self.is_expired():
            self._transition_to_expired()
            raise InvitationExpiredViolation("Cannot accept an expired invitation.")

        if not self._status.can_transition_to(InvitationStatus.ACCEPTED):
            raise InvalidInvitationStatusViolation(
                f"Cannot accept invitation in status {self._status.value}."
            )

        self._ata_a(respondida_por)
        now = ahora_utc_sin_zona()
        self._status = InvitationStatus.ACCEPTED
        self._responded_at = now
        self._updated_at = now

    def decline(self, respondida_por: UserId | None = None) -> None:
        """Rechaza la invitacion (PENDING -> DECLINED). Como `accept`, la ata a quien
        responde si no lo estaba. Una en espera no caduca: se rechaza siempre."""
        if not self.is_on_hold() and self.is_expired():
            self._transition_to_expired()
            raise InvitationExpiredViolation("Cannot decline an expired invitation.")

        if not self._status.can_transition_to(InvitationStatus.DECLINED):
            raise InvalidInvitationStatusViolation(
                f"Cannot decline invitation in status {self._status.value}."
            )

        self._ata_a(respondida_por)
        now = ahora_utc_sin_zona()
        self._status = InvitationStatus.DECLINED
        self._responded_at = now
        self._updated_at = now

    def reject_for_no_room(self) -> None:
        """Rechaza la invitacion por falta de plazas (PENDING u ON_HOLD -> NO_ROOM, #710).

        La rechaza la aplicacion, no el invitado: al ocuparse la ultima plaza (BE
        #359) o, si esperaba, al empezar o cancelarse la competicion (P3).
        """
        if not self._status.can_transition_to(InvitationStatus.NO_ROOM):
            raise InvalidInvitationStatusViolation(
                f"Cannot reject for no room an invitation in status {self._status.value}."
            )
        now = ahora_utc_sin_zona()
        self._status = InvitationStatus.NO_ROOM
        self._responded_at = now
        self._updated_at = now

    def put_on_hold(self) -> None:
        """Se cierra la inscripcion: espera a que se reabra (PENDING -> ON_HOLD, P1).

        No se pierde, como pasaba con NO_ROOM hasta el 15 nov 2026: si el
        organizador reabre, vuelve a PENDING (`resume`).
        """
        if not self._status.can_transition_to(InvitationStatus.ON_HOLD):
            raise InvalidInvitationStatusViolation(
                f"Cannot put on hold an invitation in status {self._status.value}."
            )
        self._status = InvitationStatus.ON_HOLD
        self._updated_at = ahora_utc_sin_zona()

    def resume(self) -> None:
        """Se reabre la inscripcion: se puede aceptar otra vez (ON_HOLD -> PENDING, P2).

        Con 7 días nuevos para responder: esperando no caducaba (Agustín, 15 nov 2026).
        """
        if not self.is_on_hold():
            raise InvalidInvitationStatusViolation(
                f"Cannot resume an invitation in status {self._status.value}."
            )
        now = ahora_utc_sin_zona()
        self._status = InvitationStatus.PENDING
        self._expires_at = now + timedelta(days=INVITATION_EXPIRATION_DAYS)
        self._updated_at = now

    def cancel(self) -> None:
        """La retira quien invita (PENDING u ON_HOLD -> CANCELLED, BE #359).

        Sin aviso al invitado: en sus invitaciones pasa a cancelada y ya no se
        puede aceptar.
        """
        if not self._status.can_transition_to(InvitationStatus.CANCELLED):
            raise InvalidInvitationStatusViolation(
                f"Cannot cancel an invitation in status {self._status.value}."
            )
        now = ahora_utc_sin_zona()
        self._status = InvitationStatus.CANCELLED
        self._responded_at = now
        self._updated_at = now

    def check_expiration(self) -> None:
        """Verifica y actualiza el estado si la invitacion ha expirado; en espera no caduca."""
        if self.is_expired():
            self._transition_to_expired()

    def _transition_to_expired(self) -> None:
        """Transiciona internamente a EXPIRED: solo una pendiente; en espera no caduca."""
        if self.is_pending():
            self._status = InvitationStatus.EXPIRED
            self._updated_at = ahora_utc_sin_zona()

    # ===========================================
    # METODOS ESPECIALES
    # ===========================================

    def __str__(self) -> str:
        return (
            f"Invitation({self._invitee_email} -> Competition {self._competition_id}, "
            f"{self._status.value})"
        )

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Invitation) and self._id == other._id

    def __hash__(self) -> int:
        return hash(self._id)
