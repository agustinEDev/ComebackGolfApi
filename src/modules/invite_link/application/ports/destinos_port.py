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


@dataclass(frozen=True)
class EntradaEnElDestino:
    """Si ya estaba dentro antes de entrar (entrar dos veces no cambia nada)."""

    already_in: bool


class DestinoNoDisponibleError(Exception):
    """El destino no deja entrar: `CLOSED` o `FULL`."""

    def __init__(self, motivo: EstadoDeLaEntrada):
        self.motivo = motivo
        super().__init__(f"Target not available: {motivo}")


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
    async def ficha(self, kind: InviteTargetKind, target_id: UUID) -> FichaDelDestino | None:
        """La ficha del destino; None si ya no existe."""

    @abstractmethod
    async def entrar(
        self, kind: InviteTargetKind, target_id: UUID, user_id: UserId, link_id: UUID
    ) -> EntradaEnElDestino:
        """
        Le hace entrar con las reglas del destino, apuntando el enlace.

        Raises:
            DestinoNoDisponibleError: Si está cerrado o lleno
            PerfilIncompletoParaEntrarError: Si le falta el género o el hándicap
            DestinoDesaparecidoError: Si el destino ya no existe
        """


class DestinoDesaparecidoError(Exception):
    """El destino del enlace ya no existe (se borró)."""
