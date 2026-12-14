"""Lo que da un listado de competiciones a su vista (ADR-066)."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.value_objects.competition_id import CompetitionId


@dataclass(frozen=True)
class ListadoDeCompeticiones:
    """
    Las competiciones de un listado, ya con la regla del privado aplicada, y las solicitudes
    de quien mira en las que solo tiene eso (`solicitudes`): la vista las pinta reducidas
    sin volver a calcular la regla.
    """

    competiciones: list[Competition]
    solicitudes: dict[CompetitionId, Enrollment] = field(default_factory=dict)

    def con(self, competiciones: Sequence[Competition]) -> "ListadoDeCompeticiones":
        """Otra selección de estas (filtrada o reunida), con las solicitudes que le tocan."""
        dentro = {c.id for c in competiciones}
        return ListadoDeCompeticiones(
            list(competiciones),
            {k: v for k, v in self.solicitudes.items() if k in dentro},
        )
