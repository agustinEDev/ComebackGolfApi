"""
Caso de Uso: El resumen público de una competición (release social 3, L5, 28 oct 2026).

La clasificación se abre por enlace sin sesión, y su página necesita saber qué
pintar sin la ficha, que pide sesión: si es una Ryder o un stroke play, y si es
privada para decir que solo la ven quienes participan. Solo eso: nombre, tipo,
estado, visibilidad y fechas.

De un privado, a quien no lo ve (ni la regla de la ficha, `quien_ve_la_privada`, ni su
solicitud pendiente, ni la llave de lo jugado) solo le sale lo que lee esa página: visibilidad, tipo, si es por
equipos y estado. Sin nombre ni fechas (11 dic 2026, ADR-066).
"""

from src.modules.competition.application.dto.competition_dto import (
    CompetitionSummaryDTO,
    GetCompetitionSummaryRequestDTO,
)
from src.modules.competition.application.exceptions import CompetitionNotFoundError
from src.modules.competition.application.ports.eventos_de_amigos_interface import (
    EventosDeAmigosInterface,
)
from src.modules.competition.application.services.lo_jugado_de_una_privada import con_la_llave
from src.modules.competition.application.services.quien_ve_la_privada import la_ve_o_la_pidio
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.visibility import Visibility
from src.modules.user.domain.value_objects.user_id import UserId


class GetCompetitionSummaryUseCase:
    """Lo mínimo de una competición para su página pública."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        eventos: EventosDeAmigosInterface | None = None,
    ):
        """
        Args:
            uow: Unit of Work del módulo
            eventos: La llave de lo jugado (amigos con evento); sin ella, ninguna llave
        """
        self._uow = uow
        self._eventos = eventos

    async def execute(self, request: GetCompetitionSummaryRequestDTO) -> CompetitionSummaryDTO:
        """
        Raises:
            CompetitionNotFoundError: Si no existe
        """
        competition_id = request.competition_id
        quien = UserId(str(request.viewer_id)) if request.viewer_id is not None else None
        async with self._uow:
            competicion = await self._uow.competitions.find_by_id(CompetitionId(competition_id))
            if competicion is None:
                raise CompetitionNotFoundError(f"No existe la competición {competition_id}")
            entero = competicion.visibility is Visibility.PUBLIC or (
                quien is not None
                and await la_ve_o_la_pidio(
                    self._uow,
                    competicion,
                    quien,
                    es_admin=request.is_admin,
                    email=request.viewer_email,
                )
            )
        if not entero and quien is not None:
            # La llave de lo jugado, fuera del uow: la clasificación que ya ve, con su nombre
            llave = await con_la_llave(False, competicion.id, quien, self._eventos)
            entero = llave.ve_la_clasificacion
        # De una vez: lo que lee la página siempre; id, nombre y fechas, solo a quien lo ve
        return CompetitionSummaryDTO(
            tournament_type=competicion.tournament_type.value,
            has_teams=competicion.tournament_type.has_teams,
            status=competicion.status.value,
            visibility=competicion.visibility.value,
            id=competicion.id.value if entero else None,
            name=str(competicion.name) if entero else None,
            start_date=competicion.dates.start_date if entero else None,
            end_date=competicion.dates.end_date if entero else None,
        )
