"""
Adaptador: si lo compartido sigue existiendo, y qué pantalla de la web lo enseña (ADR-068).

La general de un torneo abre su clasificación (#189); una franja, un partido o una partida
de stroke play, su torneo; una partida rápida, su vista de solo lectura (que lleva a quien la
juega a su anotación). Las estadísticas siempre existen mientras exista quien las compartió
(al borrar su cuenta se borran sus compartidos); qué abren (las suyas o su perfil) depende de
quien mira, y eso lo decide la ficha.
"""

from uuid import UUID

from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.match_id import MatchId
from src.modules.competition.domain.value_objects.partida_id import PartidaId
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.share.application.ports.lectura_port import Destino, IDestinosDeLosCompartidos
from src.modules.share.domain.value_objects.share_kind import ShareScope


class DestinosAdapter(IDestinosDeLosCompartidos):
    """Los destinos de los torneos y de las partidas rápidas."""

    def __init__(
        self,
        competition_uow: CompetitionUnitOfWorkInterface,
        quick_match_uow: QuickMatchUnitOfWorkInterface,
    ):
        self._uow = competition_uow
        self._rapidas = quick_match_uow

    async def pantalla_de(self, scope: ShareScope, target_id: UUID) -> Destino | None:
        if scope is ShareScope.PROFILE:
            return Destino(None)
        if scope is ShareScope.QUICK_MATCH:
            async with self._rapidas:
                rapida = await self._rapidas.quick_matches.find_by_id(QuickMatchId(target_id))
            return Destino(f"/quick-matches/{target_id}/shared") if rapida is not None else None
        torneo = await self._torneo_de(scope, target_id)
        if torneo is None:
            return None
        # La general abre la clasificación del torneo (#189); lo demás, su ficha, hasta
        # tener una pantalla propia.
        if scope is ShareScope.OVERALL:
            return Destino(f"/competitions/{torneo}/leaderboard")
        return Destino(f"/competitions/{torneo}")

    async def _torneo_de(self, scope: ShareScope, target_id: UUID) -> UUID | None:
        async with self._uow:
            if scope is ShareScope.OVERALL:
                competicion = await self._uow.competitions.find_by_id(CompetitionId(target_id))
                return competicion.id.value if competicion is not None else None
            if scope is ShareScope.STROKE_GROUP:
                partida = await self._uow.partidas.find_by_id(PartidaId(target_id))
                return partida.competition_id.value if partida is not None else None
            ronda_id = target_id
            if scope is ShareScope.RYDER_MATCH:
                partido = await self._uow.matches.find_by_id(MatchId(target_id))
                if partido is None:
                    return None
                ronda_id = partido.round_id.value
            ronda = await self._uow.rounds.find_by_id(RoundId(ronda_id))
            return ronda.competition_id.value if ronda is not None else None
