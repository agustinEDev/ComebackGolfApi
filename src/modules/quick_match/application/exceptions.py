"""Excepciones compartidas de la capa de aplicacion del modulo QuickMatch."""

from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada
from src.shared.domain.value_objects.motivo_del_hueco import MotivoDelHueco


class QuickMatchNotFoundError(Exception):
    """La partida rapida no existe."""

    pass


class GolfCourseNotFoundError(Exception):
    """El campo de golf indicado no existe."""

    pass


class GolfCourseNotApprovedError(Exception):
    """El campo de golf indicado no esta aprobado."""

    pass


class InvalidTeeSelectionError(Exception):
    """El tee (categoria/genero) elegido no existe en el campo de golf de la partida."""

    pass


class FriendUserNotFoundError(Exception):
    """El usuario a añadir como amigo no existe."""

    pass


class NotFriendsError(Exception):
    """Solo se puede añadir directamente a usuarios con amistad ACCEPTED."""

    pass


class NotQuickMatchCreatorError(Exception):
    """Solo el creador de la partida puede realizar esta accion."""

    pass


class NotAuthorizedToRemoveError(Exception):
    """Solo el creador o el propio participante pueden eliminarlo de la partida."""

    pass


class NotQuickMatchParticipantError(Exception):
    """El usuario no es participante de esta partida rapida."""

    pass


class TargetParticipantNotFoundError(Exception):
    """El participante objetivo no existe en esta partida rapida."""

    pass


class NotAScorerError(Exception):
    """El usuario no esta configurado como anotador de esta partida."""

    pass


class InvalidParticipantError(Exception):
    """Un jugador que no se puede construir (un invitado con el nombre en blanco)."""

    pass


class QuickMatchIdTakenError(Exception):
    """El id que manda el cliente ya es de una partida de otro creador (FE #848)."""

    pass


class QuickMatchNotSharedError(Exception):
    """
    Quien mira no puede ver esta partida de un amigo (bloque K): no es amigo de
    nadie que la comparta, o la partida no esta terminada.
    """

    pass


class EntradaPorEnlaceNoDisponibleError(Exception):
    """
    Con el enlace de invitación no se entra en la partida (ADR-066): `CLOSED` (ya no está
    pendiente, o le quitó el creador) o `FULL` (sin hueco).
    """

    def __init__(self, motivo: EstadoDeLaEntrada):
        self.motivo = motivo
        super().__init__(f"Cannot join through the invite link: {motivo}")


class PerfilIncompletoParaOcuparError(Exception):
    """
    Para ocupar un hueco de una partida sin empezar le falta algo de su perfil (ADR-066):
    `HANDICAP_REQUIRED` (un Stableford o un Medal con hándicap, y ni el hueco ni su cuenta
    lo tienen) o `GENDER_REQUIRED` (el hueco no tiene barras y sin género no se eligen).
    """

    def __init__(self, error_code: str):
        self.error_code = error_code
        super().__init__(error_code)


class HuecoReservadoNoDisponibleError(Exception):
    """
    No se ocupa ese hueco reservado (ADR-066): `SLOT_TAKEN` (ya lo ocupó otro, o no es un
    hueco) o `ALREADY_PLAYING` (quien lo pide ya juega en la partida).
    """

    def __init__(self, motivo: MotivoDelHueco):
        self.motivo = motivo
        super().__init__(f"Cannot claim the reserved slot: {motivo}")


class PendingSettingsChangedError(Exception):
    """
    «Confirmar e iniciar» la partida que el asistente guardó sin empezar (ADR-067) con otro
    campo, formato, porcentaje, modo o barra del creador: 409. La web no deja cambiarlos con
    un invitado por WhatsApp; si hiciera falta, «Cancelar» y empezar de nuevo.
    """

    error_code = "PENDING_SETTINGS_CHANGED"


class NotFromWizardError(Exception):
    """
    Preparar un sitio de WhatsApp, o borrar la partida, solo en la que el asistente guardó sin
    empezar (`from_wizard`, ADR-067): otra pendiente se cancela con `/cancel`. 409.
    """

    error_code = "QUICK_MATCH_NOT_FROM_WIZARD"


class PlayersBlockedError(Exception):
    """
    Entre un amigo que se añade y alguien que ya juega en la partida hay un bloqueo (en
    cualquier sentido): no se añade. 409 con un texto genérico, sin decir quién ni con quién.
    """

    error_code = "PLAYERS_BLOCKED"
