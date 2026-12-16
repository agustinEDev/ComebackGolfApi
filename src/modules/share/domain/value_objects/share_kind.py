"""
Qué se comparte, de dónde y con qué tema (ADR-068).

Solo dos cosas (Agustín, 16 dic 2026): una clasificación o una tarjeta, más las
estadísticas del perfil. Aquí están las que ya se pueden compartir; las demás llegan con
su implementación.
"""

from enum import StrEnum


class ShareKind(StrEnum):
    """Qué se comparte."""

    STANDINGS = "STANDINGS"


class ShareScope(StrEnum):
    """
    De dónde sale, con el id que guarda el compartido como destino:

    - OVERALL: la general de un torneo (id del torneo). Ryder: el marcador por equipos.
    - ROUND: la de una franja de stroke play (id de la franja), la de la pantalla de la
      partida.
    - RYDER_MATCH: un enfrentamiento de la Ryder (id del partido): sus jugadores y su
      resultado.
    """

    OVERALL = "OVERALL"
    ROUND = "ROUND"
    RYDER_MATCH = "RYDER_MATCH"


class Theme(StrEnum):
    """El tema de la imagen; su valor es el nombre del fichero (`light.png`, `dark.png`)."""

    LIGHT = "light"
    DARK = "dark"
