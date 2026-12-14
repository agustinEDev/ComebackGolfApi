"""
Lo que impide borrar una cuenta todavía (2 dic 2026, ADR-059).

Una cuenta se borra (se anonimiza) salvo que esté en algo que sigue en juego. Cada cosa
que lo impide va en la respuesta 409, para que la app le diga al usuario qué es: el
torneo o la partida, su id y su papel en ello. Sin datos de otros jugadores.
"""

from dataclasses import dataclass
from enum import StrEnum


class BlockerType(StrEnum):
    """En qué está: un torneo o una partida rápida."""

    COMPETITION = "competition"
    QUICK_MATCH = "quick_match"


class BlockerRole(StrEnum):
    """Su papel en ello (con varios en un torneo, se dice el más alto)."""

    # En un torneo sin terminar ni cancelar
    ENROLLED = "enrolled"  # inscrito (aprobado)
    # Pidió plaza y aún no se la han dado. Ya no se da: una solicitud se retira sola al
    # borrar la cuenta (11 dic 2026). Se queda por compatibilidad: la web aún lo traduce
    REQUESTED = "requested"
    INVITED = "invited"  # invitado, sin responder
    ORGANIZER = "organizer"  # lo creó
    CAPTAIN = "captain"
    VICE_CAPTAIN = "vice_captain"
    PAIRED = "paired"  # en un partido
    # En una partida rápida sin terminar ni cancelar
    CREATOR = "creator"
    PLAYER = "player"


@dataclass(frozen=True)
class AccountBlocker:
    """
    Una cosa que impide borrar la cuenta.

    `name` es el nombre del torneo o, en una partida rápida, cuándo se juega (fecha y hora
    ISO 8601 con su zona, UTC: la app la pinta en la de quien mira): nunca los nombres de
    los demás jugadores.
    """

    type: BlockerType
    id: str
    name: str
    role: BlockerRole
