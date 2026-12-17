"""
Qué se comparte, de dónde y con qué tema (ADR-068).

Solo dos cosas (Agustín, 16 dic 2026): una clasificación o una tarjeta, más las
estadísticas del perfil.
"""

from enum import StrEnum
from uuid import UUID


class ShareKind(StrEnum):
    """Qué se comparte."""

    STANDINGS = "STANDINGS"
    SCORECARD = "SCORECARD"
    STATS = "STATS"


class ShareScope(StrEnum):
    """
    De dónde sale, con el id que guarda el compartido como destino:

    - OVERALL: la general de un torneo (id del torneo). Ryder: el marcador por equipos.
    - ROUND: la de una franja de stroke play (id de la franja), la de la pantalla de la
      partida.
    - RYDER_MATCH: un enfrentamiento de la Ryder (id del partido): sus jugadores y su
      resultado, o la tarjeta de uno de ellos.
    - QUICK_MATCH: una partida rápida (su id): su clasificación, o la tarjeta de uno.
    - STROKE_GROUP: la partida de una franja de stroke play (su id): la tarjeta de uno.
    - PROFILE: las estadísticas de quien comparte (sin destino: son las suyas).
    """

    OVERALL = "OVERALL"
    ROUND = "ROUND"
    RYDER_MATCH = "RYDER_MATCH"
    QUICK_MATCH = "QUICK_MATCH"
    STROKE_GROUP = "STROKE_GROUP"
    PROFILE = "PROFILE"


class Theme(StrEnum):
    """El tema de la imagen; su valor es el nombre del fichero (`light.png`, `dark.png`)."""

    LIGHT = "light"
    DARK = "dark"


# Lo que se puede compartir de cada sitio (ADR-068)
ALCANCES: dict[ShareKind, frozenset[ShareScope]] = {
    ShareKind.STANDINGS: frozenset(
        {ShareScope.OVERALL, ShareScope.ROUND, ShareScope.RYDER_MATCH, ShareScope.QUICK_MATCH}
    ),
    ShareKind.SCORECARD: frozenset(
        {ShareScope.RYDER_MATCH, ShareScope.STROKE_GROUP, ShareScope.QUICK_MATCH}
    ),
    ShareKind.STATS: frozenset({ShareScope.PROFILE}),
}


def peticion_valida(
    kind: ShareKind, scope: ShareScope, target_id: UUID | None, subject_id: UUID | None
) -> bool:
    """
    Si ese tipo va con ese alcance y lleva lo que necesita: una clasificación, su destino;
    una tarjeta, su destino y el jugador; unas estadísticas, nada (son las de quien comparte).
    """
    if scope not in ALCANCES[kind]:
        return False
    if kind is ShareKind.STATS:
        return target_id is None and subject_id is None
    if kind is ShareKind.SCORECARD:
        return target_id is not None and subject_id is not None
    return target_id is not None and subject_id is None
