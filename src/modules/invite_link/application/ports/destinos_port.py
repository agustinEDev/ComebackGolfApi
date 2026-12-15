"""
El puerto hacia los destinos de los enlaces: los torneos y las partidas rápidas (ADR-066).

El módulo de enlaces no sabe de inscripciones ni de participantes: pregunta la ficha de
un destino y pide que alguien entre, y cada módulo aplica sus reglas.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada
from src.shared.domain.value_objects.motivo_del_hueco import MotivoDelHueco


@dataclass(frozen=True)
class HuecoReservado:
    """
    Un hueco reservado sin ocupar de una partida, con la barra que le puso el creador: la
    que ve preseleccionada quien abre su enlace personal (ADR-067).
    """

    participant_id: UUID
    tee_color: str | None = None
    tee_gender: str | None = None
    # Si quien lo ocupe puede cambiar la barra: solo con la partida sin empezar
    tee_editable: bool = False
    # Una invitación personal de torneo ya atada a una cuenta que aún no la aceptó
    taken_by: UserId | None = None


@dataclass(frozen=True)
class FichaDelDestino:
    """Lo que el enlace enseña de su destino, y quién lo creó."""

    creator_id: UserId
    name: str | None
    # El primer día de un torneo; una partida no tiene día propio: `played_at`
    date: date | None
    course_name: str | None
    format: str | None
    free_places: int | None
    state: EstadoDeLaEntrada
    # Cuándo se juega una partida (al empezar, o al crearla), en UTC sin zona: su día
    # se dice en la zona de quien invita
    played_at: datetime | None = None
    # Los jugadores con cuenta ya dentro de una partida (con el creador): un bloqueo con
    # cualquiera de ellos cierra la puerta (B1). En un torneo, vacío: cuenta el creador
    players: frozenset[UserId] = frozenset()
    # Los huecos reservados sin ocupar de una partida, mientras se pueden ocupar
    reserved_slots: tuple[HuecoReservado, ...] = ()
    # Si puede pedir aprobar cada entrada: solo un torneo privado (decisión del dueño)
    approval_allowed: bool = False
    # Si quien mira (con sesión) ya está invitado por el organizador: entraría directo
    viewer_invited: bool = False
    # En un torneo, si se entra ahora con una invitación personal (sus reglas, ADR-067); y
    # las personales que se quedaron sin plaza
    personal_state: EstadoDeLaEntrada | None = None
    full_slots: frozenset[UUID] = frozenset()

    def hueco(self, participant_id: UUID | None) -> HuecoReservado | None:
        """Ese hueco, si está libre y se puede ocupar; None si no."""
        return next((h for h in self.reserved_slots if h.participant_id == participant_id), None)


@dataclass(frozen=True)
class EntradaEnElDestino:
    """
    Si ya estaba dentro antes de entrar (entrar dos veces no cambia nada). Al ocupar un
    hueco reservado, su nombre, y si la partida estaba terminada (hay que publicar lo suyo
    después de guardar).
    """

    already_in: bool
    slot_name: str | None = None
    finished: bool = False
    # Lo que tiene es una solicitud por aprobar (el enlace pide aprobar cada entrada): no
    # está dentro (`already_in` es solo eso); `repeated_request`, si ya la tenía
    pending_approval: bool = False
    repeated_request: bool = False


class DestinoNoDisponibleError(Exception):
    """El destino no deja entrar: `CLOSED` o `FULL`."""

    def __init__(self, motivo: EstadoDeLaEntrada):
        self.motivo = motivo
        super().__init__(f"Target not available: {motivo}")


class HuecoNoDisponibleError(Exception):
    """No se ocupa ese hueco: `SLOT_TAKEN` (ocupado, o no es un hueco) o `ALREADY_PLAYING`."""

    def __init__(self, motivo: MotivoDelHueco):
        self.motivo = motivo
        super().__init__(f"Reserved slot not available: {motivo}")


class BarraNoValidaError(Exception):
    """La barra que elige quien entra no es del campo de la partida (ADR-067)."""

    error_code = "INVALID_TEE"

    def __init__(self) -> None:
        super().__init__("Invalid tee for this golf course")


class BarraFijaError(Exception):
    """
    Quien entra elige otra barra y la partida ya empezó: juega con la del hueco (decisión
    del dueño, 14 dic 2026, ADR-067).
    """

    error_code = "TEE_LOCKED"

    def __init__(self) -> None:
        super().__init__("The tee can only change before the quick match starts")


class PerfilIncompletoParaEntrarError(Exception):
    """
    Le falta algo de su perfil para entrar (`GENDER_REQUIRED`, `HANDICAP_REQUIRED`): la
    web se lo pide y lo vuelve a intentar.
    """

    def __init__(self, error_code: str):
        self.error_code = error_code
        super().__init__(error_code)


class IDestinosDeLosEnlaces(ABC):
    """Los torneos y las partidas rápidas, vistos desde los enlaces."""

    @abstractmethod
    async def ficha(
        self, kind: InviteTargetKind, target_id: UUID, viewer: UserId | None = None
    ) -> FichaDelDestino | None:
        """La ficha del destino; None si ya no existe. Con `viewer`, si ya está invitado."""

    @abstractmethod
    async def entrar(
        self,
        kind: InviteTargetKind,
        target_id: UUID,
        user_id: UserId,
        link_id: UUID,
        requires_approval: bool = False,
    ) -> EntradaEnElDestino:
        """
        Le hace entrar con las reglas del destino, apuntando el enlace. Con
        `requires_approval` (un torneo), deja su solicitud para el organizador.

        Raises:
            DestinoNoDisponibleError: Si está cerrado o lleno
            PerfilIncompletoParaEntrarError: Si le falta el género o el hándicap
            DestinoDesaparecidoError: Si el destino ya no existe
        """

    @abstractmethod
    async def reclamar(
        self,
        kind: InviteTargetKind,
        target_id: UUID,
        user_id: UserId,
        link_id: UUID,
        participant_id: UUID,
        tee_color: str | None = None,
        tee_gender: str | None = None,
    ) -> EntradaEnElDestino:
        """
        Ocupa con su cuenta el hueco reservado `participant_id` de una partida (ADR-066).
        Con `tee_color` (y `tee_gender`), juega con esa barra en vez de la del hueco
        (ADR-067); sin ella, o la misma, con la del hueco.

        Raises:
            DestinoNoDisponibleError: CLOSED (un torneo no tiene huecos)
            HuecoNoDisponibleError: SLOT_TAKEN o ALREADY_PLAYING
            BarraNoValidaError: Si el campo no tiene esa barra
            BarraFijaError: Si es otra y la partida ya empezó
            DestinoDesaparecidoError: Si el destino ya no existe
        """

    @abstractmethod
    async def comprueba_la_barra(
        self,
        kind: InviteTargetKind,
        target_id: UUID,
        participant_id: UUID,
        tee_color: str,
        tee_gender: str | None,
    ) -> None:
        """
        Mira, sin bloquear nada, que el campo de la partida tiene la barra que eligió quien
        entra (si no es la del hueco). Se llama antes de bloquear el enlace: ocupar la vuelve
        a mirar con la partida bloqueada (ADR-067).

        Raises:
            BarraNoValidaError: Si el campo no la tiene
            BarraFijaError: Si es otra que la del hueco y la partida ya empezó
        """

    @abstractmethod
    async def aprueba_las_solicitudes(
        self,
        kind: InviteTargetKind,
        target_id: UUID,
        organizador: UserId,
        link_id: UUID,
    ) -> list[UserId]:
        """
        Aprueba, por orden de llegada y mientras haya plaza, las solicitudes que llegaron por
        el enlace `link_id` al apagar el organizador la aprobación, con las reglas de aprobar
        una a mano y solo con el destino abierto al enlace; las que no caben siguen
        pendientes. Va en la transacción del cambio, con el enlace bloqueado. Devuelve
        quiénes entraron, por orden de llegada.
        """

    @abstractmethod
    async def publica_lo_ocupado(
        self, kind: InviteTargetKind, target_id: UUID, user_id: UserId
    ) -> None:
        """
        Publica lo de quien acaba de ocupar el hueco de una partida terminada (su resultado
        y sus logros, en su sitio) y reescribe los de los demás. Se llama con la entrada ya
        confirmada, nunca dentro de su transacción.
        """


class DestinoDesaparecidoError(Exception):
    """El destino del enlace ya no existe (se borró)."""
