"""
Adaptadores: las clasificaciones de los torneos, vistas desde compartir (ADR-068).

Se leen con los casos de uso de competition y quien comparte como quien mira, así que sus
reglas (privadas, la llave de los amigos, admin) se aplican tal cual; aquí solo se traducen
sus respuestas y sus errores. Lo que no ve y lo que no existe dan el mismo error.
"""

from uuid import UUID

from src.modules.competition.application.dto.partidas_dto import StandingsResponseDTO
from src.modules.competition.application.dto.scoring_dto import (
    LeaderboardMatchDTO,
    LeaderboardResponseDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    PartidasError,
)
from src.modules.competition.application.services.lo_jugado_de_una_privada import NoPuedeVerloError
from src.modules.competition.application.use_cases.clasificaciones_use_case import (
    ClasificacionDeLaFranjaUseCase,
    ClasificacionGeneralUseCase,
)
from src.modules.competition.application.use_cases.get_leaderboard_use_case import (
    GetLeaderboardUseCase,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.match_id import MatchId
from src.modules.competition.domain.value_objects.match_status import MatchStatus
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.competition.domain.value_objects.round_status import RoundStatus
from src.modules.share.application.exceptions import (
    MotivoNoDisponible,
    ShareNotAvailableError,
    ShareTargetNotFoundError,
)
from src.modules.share.application.ports.lectura_port import (
    ClasificacionLeida,
    FilaLeida,
    IDestinosDeLosCompartidos,
    ILectorDeClasificaciones,
    TablaLeida,
)
from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    MarcadorRyder,
    PartidoRyder,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareScope
from src.modules.user.domain.value_objects.user_id import UserId

# Lo que el dueño no deja ver o no existe: un solo error
_NO_LA_VE = (NoPuedeVerloError, CompetitionNotFoundError, PartidasError)
# Lo que no se comparte nunca, como si no existiera: ni el cancelado ni el borrador
_NO_EXISTE = {CompetitionStatus.CANCELLED, CompetitionStatus.DRAFT}


class LectorDeClasificacionesAdapter(ILectorDeClasificaciones):
    """La general (Ryder o stroke play), la de una franja y un enfrentamiento de la Ryder."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        leaderboard: GetLeaderboardUseCase,
        general: ClasificacionGeneralUseCase,
        franja: ClasificacionDeLaFranjaUseCase,
    ):
        self._uow = uow
        self._leaderboard = leaderboard
        self._general = general
        self._franja = franja

    async def lee(
        self, scope: ShareScope, target_id: UUID, quien: UserId, es_admin: bool
    ) -> ClasificacionLeida:
        try:
            if scope is ShareScope.OVERALL:
                return await self._general_de(target_id, quien, es_admin)
            if scope is ShareScope.ROUND:
                return await self._de_la_franja(target_id, quien, es_admin)
            return await self._enfrentamiento(target_id, quien, es_admin)
        except _NO_LA_VE as error:
            raise ShareTargetNotFoundError("Share target not found") from error

    async def _general_de(self, torneo: UUID, quien: UserId, es_admin: bool) -> ClasificacionLeida:
        """La Ryder, su marcador; un stroke play, su tabla. Con la puerta del dueño."""
        competicion = await self._competicion(torneo)
        if not competicion.tournament_type.has_teams:
            tabla = await self._general.execute(torneo, quien=quien, es_admin=es_admin)
            return _leida(competicion, _estado_del_torneo(competicion), _tabla(tabla))
        marcador = await self._leaderboard.execute(str(torneo), quien=quien, es_admin=es_admin)
        contenido = MarcadorRyder(
            marcador.team_a_name,
            marcador.team_b_name,
            marcador.team_a_points,
            marcador.team_b_points,
        )
        return _leida(competicion, _estado_del_torneo(competicion), contenido)

    async def _de_la_franja(
        self, franja: UUID, quien: UserId, es_admin: bool
    ) -> ClasificacionLeida:
        tabla = await self._franja.execute(franja, quien=quien, es_admin=es_admin)
        ronda = await self._ronda(franja)
        competicion = await self._competicion(ronda.competition_id.value)
        # Terminada ella o el torneo, FINAL; si no, en juego mientras el torneo lo esté
        estado = _estado_del_torneo(competicion)
        if ronda.status is RoundStatus.COMPLETED:
            estado = EstadoDelJuego.FINAL
        return _leida(competicion, estado, _tabla(tabla), dia=ronda.round_date)

    async def _enfrentamiento(
        self, partido_id: UUID, quien: UserId, es_admin: bool
    ) -> ClasificacionLeida:
        async with self._uow:
            partido = await self._uow.matches.find_by_id(MatchId(partido_id))
        if partido is None:
            raise CompetitionNotFoundError("Match not found")
        ronda = await self._ronda(partido.round_id.value)
        torneo = ronda.competition_id.value
        marcador = await self._leaderboard.execute(str(torneo), quien=quien, es_admin=es_admin)
        visto = next((m for m in marcador.matches if m.match_id == str(partido_id)), None)
        if visto is None:
            # Con la llave solo salen los partidos de sus amigos (27 oct 2026)
            raise NoPuedeVerloError()
        competicion = await self._competicion(torneo)
        estado = _estado_del_partido(partido.status, visto)
        return _leida(
            competicion,
            estado,
            _partido(marcador, visto),
            dia=ronda.round_date,
            player_ids=tuple(
                UUID(p.user_id) if p.user_id is not None else None
                for p in (*visto.team_a_players, *visto.team_b_players)
            ),
        )

    async def _competicion(self, torneo: UUID) -> Competition:
        async with self._uow:
            competicion = await self._uow.competitions.find_by_id(CompetitionId(torneo))
        if competicion is None or competicion.status in _NO_EXISTE:
            raise CompetitionNotFoundError("Competition not found")
        return competicion

    async def _ronda(self, ronda_id: UUID) -> Round:
        async with self._uow:
            ronda = await self._uow.rounds.find_by_id(RoundId(ronda_id))
        if ronda is None:
            raise CompetitionNotFoundError("Round not found")
        return ronda


class DestinosDeCompetitionAdapter(IDestinosDeLosCompartidos):
    """El torneo de un destino, mientras exista (el partido regenerado ya no)."""

    def __init__(self, uow: CompetitionUnitOfWorkInterface):
        self._uow = uow

    async def competicion_de(self, scope: ShareScope, target_id: UUID) -> UUID | None:
        async with self._uow:
            if scope is ShareScope.OVERALL:
                competicion = await self._uow.competitions.find_by_id(CompetitionId(target_id))
                return competicion.id.value if competicion is not None else None
            ronda_id = target_id
            if scope is ShareScope.RYDER_MATCH:
                partido = await self._uow.matches.find_by_id(MatchId(target_id))
                if partido is None:
                    return None
                ronda_id = partido.round_id.value
            ronda = await self._uow.rounds.find_by_id(RoundId(ronda_id))
            return ronda.competition_id.value if ronda is not None else None


def _estado_del_torneo(competicion: Competition) -> EstadoDelJuego | None:
    """Terminado, FINAL; en juego, LIVE; en inscripciones o cerrado, sin empezar."""
    if competicion.status is CompetitionStatus.COMPLETED:
        return EstadoDelJuego.FINAL
    if competicion.status is CompetitionStatus.IN_PROGRESS:
        return EstadoDelJuego.LIVE
    return None


def _estado_del_partido(estado: MatchStatus, partido: LeaderboardMatchDTO) -> EstadoDelJuego | None:
    """
    Sin empezar, o empezado sin ningún hoyo: nada que enseñar. Terminado (también por
    walkover o concedido) sin resultado: no se comparte, nunca un «AS» inventado.

    Raises:
        ShareNotAvailableError: NO_RESULT si está terminado sin resultado
    """
    if estado is MatchStatus.SCHEDULED:
        return None
    if estado is MatchStatus.IN_PROGRESS:
        return EstadoDelJuego.LIVE if partido.standing else None
    if partido.result is None:
        raise ShareNotAvailableError(MotivoNoDisponible.NO_RESULT)
    return EstadoDelJuego.FINAL


def _leida(
    competicion: Competition,
    estado: EstadoDelJuego | None,
    contenido: TablaLeida | MarcadorRyder | PartidoRyder,
    dia=None,
    player_ids: tuple[UUID | None, ...] = (),
) -> ClasificacionLeida:
    return ClasificacionLeida(
        titulo=competicion.name.value,
        subtitulo=competicion.tournament_type.label,
        dia=dia if dia is not None else competicion.dates.start_date,
        estado=estado,
        contenido=contenido,
        player_ids=player_ids,
    )


def _tabla(respuesta: StandingsResponseDTO) -> TablaLeida:
    return TablaLeida(
        tipo=TipoDeTabla(respuesta.tournament_type),
        filas=tuple(
            FilaLeida(
                user_id=f.user_id,
                puesto=f.position,
                empatado=f.tied,
                nombre=f.name,
                valor=f.value,
                golpes_brutos=f.gross_strokes,
                golpes_netos=f.net_strokes,
                tras=f.thru,
            )
            for f in respuesta.rows
        ),
    )


def _partido(marcador: LeaderboardResponseDTO, partido: LeaderboardMatchDTO) -> PartidoRyder:
    """Terminado, su resultado y su ganador; en juego, cómo va, quién va delante y el hoyo."""
    resultado: str | None = partido.standing
    ganador: str | None = partido.leading_team
    hoyos: int | None = partido.current_hole
    if partido.result is not None:
        resultado, ganador, hoyos = partido.result.score, partido.result.winner, None
    return PartidoRyder(
        formato=partido.match_format,
        equipo_a=marcador.team_a_name,
        equipo_b=marcador.team_b_name,
        jugadores_a=tuple(p.user_name for p in partido.team_a_players),
        jugadores_b=tuple(p.user_name for p in partido.team_b_players),
        resultado=resultado,
        ganador=ganador,
        hoyos=hoyos,
    )
