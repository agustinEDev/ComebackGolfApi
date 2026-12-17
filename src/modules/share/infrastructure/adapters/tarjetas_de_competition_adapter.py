"""
Adaptador: la tarjeta de un jugador de un torneo, vista desde compartir (ADR-068).

Con las vistas de anotar de competition y quien comparte como quien mira: la del partido de
la Ryder y la de la partida de stroke play. Solo cuenta lo VALIDADO (jugador y marcador
coinciden); una raya validada es un hoyo jugado con cero puntos. En foursomes la bola es del
bando y va a nombre de su primer jugador: la tarjeta es la de la pareja, sin puntos (no es
vuelta propia).
"""

import re
from collections.abc import Iterable
from datetime import date
from uuid import UUID

from src.modules.competition.application.dto.partidas_dto import TeeGroupScoringViewDTO
from src.modules.competition.application.dto.scoring_dto import ScoringViewResponseDTO
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    MatchNotFoundError,
    PartidaNotFoundError,
    RoundNotFoundError,
)
from src.modules.competition.application.services.lo_jugado_de_una_privada import NoPuedeVerloError
from src.modules.competition.application.use_cases.get_scoring_view_use_case import (
    GetScoringViewUseCase,
)
from src.modules.competition.application.use_cases.ver_anotacion_de_partida_use_case import (
    VerAnotacionDePartidaUseCase,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.partida_id import PartidaId
from src.modules.competition.domain.value_objects.validation_status import ValidationStatus
from src.modules.share.application.exceptions import ShareTargetNotFoundError
from src.modules.share.application.ports.lectura_port import (
    ClasificacionLeida,
    ILectorDeLoCompartido,
)
from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    HoyoDeLaTarjeta,
    TarjetaDelJugador,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId

_NO_LA_VE = (
    NoPuedeVerloError,
    CompetitionNotFoundError,
    MatchNotFoundError,
    RoundNotFoundError,
    PartidaNotFoundError,
)
# La vista de anotar de la partida de stroke play da la validación en mayúsculas; la del
# partido de la Ryder, en minúsculas (`GetScoringViewUseCase`)
_VALIDADO = ValidationStatus.MATCH.value
_VALIDADO_EN_LA_RYDER = ValidationStatus.MATCH.value.lower()
_HOYOS = 18
_FOURSOMES = "FOURSOMES"
# El partido, por su estado; la tarjeta de stroke play, por el suyo
_SIN_EMPEZAR, _EN_JUEGO = "SCHEDULED", "IN_PROGRESS"
_JUGANDO = "JUGANDO"


# El par que dice el nombre de un campo («Golf de Meis - Par 72», «Par-72», «Par.72»)
_PAR_DEL_NOMBRE = re.compile(r"\bpar[\s.-]*(\d+)\b", re.IGNORECASE)


def subtitulo(campo: str | None, hoyos: Iterable[HoyoDeLaTarjeta]) -> str | None:
    """
    «La Reserva · Par 72». Si el nombre del campo ya dice el par de la vuelta, tal cual:
    la imagen decía «Golf de Meis - Par 72 · Par 72» (iPhone de Agustín, 17 dic 2026).
    Con otro número («Par 3 Valencia», o el campo de 18 jugado a 9), el par real.
    """
    if not campo:
        return None
    par = sum(h.par for h in hoyos)
    if any(int(n) == par for n in _PAR_DEL_NOMBRE.findall(campo)):
        return campo
    return f"{campo} · Par {par}"


class LectorDeTarjetasDeTorneoAdapter(ILectorDeLoCompartido):
    """La tarjeta de un jugador de un partido de la Ryder o de una partida de stroke play."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        partido: GetScoringViewUseCase,
        partida: VerAnotacionDePartidaUseCase,
        social: SocialUnitOfWorkInterface,
    ):
        self._uow = uow
        self._partido = partido
        self._partida = partida
        self._social = social

    async def lee(
        self,
        scope: ShareScope,
        target_id: UUID,
        quien: UserId,
        es_admin: bool,
        *,
        kind: ShareKind,
        subject_id: UUID | None = None,
    ) -> ClasificacionLeida:
        try:
            if scope is ShareScope.RYDER_MATCH:
                vista = await self._partido.execute(str(target_id), quien=quien, es_admin=es_admin)
                leida = await self._de_la_ryder(vista, subject_id)
            else:
                de_la_partida = await self._partida.execute(target_id, quien, es_admin=es_admin)
                leida = await self._de_la_partida(de_la_partida, target_id, subject_id)
            # Con un bloqueo, en cualquier sentido, con alguien de la tarjeta (el jugador o su
            # pareja de foursomes): el mismo 404 que si no la viera
            async with self._social:
                bloqueos = await self._social.friendships.find_blocked_ids(quien)
            con_bloqueo = {str(b.value) for b in bloqueos}
            if any(str(j) in con_bloqueo for j in leida.player_ids if j is not None):
                raise PartidaNotFoundError("Blocked")
            return leida
        except _NO_LA_VE as error:
            raise ShareTargetNotFoundError("Share target not found") from error

    async def _de_la_ryder(
        self, vista: ScoringViewResponseDTO, subject_id: UUID | None
    ) -> ClasificacionLeida:
        jugador = next((p for p in vista.players if p.user_id == str(subject_id)), None)
        if jugador is None:
            raise CompetitionNotFoundError("Player not in the match")
        foursomes = vista.match_format == _FOURSOMES
        # En foursomes, la bola del bando, a nombre de su primer jugador
        bando = [p for p in vista.players if p.team == jugador.team] if foursomes else [jugador]
        dueno = bando[0]
        pares = {h.hole_number: h.par for h in dueno.hole_card}
        golpes = {
            entrada.hole_number: golpe
            for entrada in vista.scores
            for golpe in entrada.player_scores
            if golpe.user_id == dueno.user_id and golpe.validation_status == _VALIDADO_EN_LA_RYDER
        }
        hoyos = tuple(
            HoyoDeLaTarjeta.de(
                n,
                pares.get(n, 4),
                golpes[n].own_score if n in golpes else None,
                n in golpes and golpes[n].own_score is None,
                # En los 18, jugados o no: los hoyos donde recibe (repetido, dos golpes)
                dueno.strokes_received.count(n),
            )
            for n in range(1, _HOYOS + 1)
        )
        if vista.match_status == _SIN_EMPEZAR:
            estado = None
        elif vista.match_status == _EN_JUEGO:
            estado = EstadoDelJuego.LIVE
        else:
            estado = EstadoDelJuego.FINAL
        return ClasificacionLeida(
            titulo=await self._nombre_del_torneo(UUID(vista.competition_id)),
            subtitulo=subtitulo(vista.round_info.golf_course_name, hoyos),
            dia=_dia(vista.round_info.date),
            estado=estado,
            contenido=TarjetaDelJugador(
                nombres=tuple(p.user_name for p in bando),
                con_puntos=not foursomes,
                hoyos=hoyos,
            ),
            player_ids=tuple(UUID(p.user_id) for p in bando),
        )

    async def _de_la_partida(
        self, vista: TeeGroupScoringViewDTO, partida_id: UUID, subject_id: UUID | None
    ) -> ClasificacionLeida:
        jugador = next((p for p in vista.players if p.user_id == subject_id), None)
        if jugador is None:
            raise PartidaNotFoundError("Player not in the group")
        hoyos = tuple(
            HoyoDeLaTarjeta.de(
                h.hole,
                h.par,
                h.own_score if h.status == _VALIDADO else None,
                h.status == _VALIDADO and h.own_score is None,
                h.strokes_received,
            )
            for h in sorted(jugador.holes, key=lambda h: h.hole)
        )
        async with self._uow:
            partida = await self._uow.partidas.find_by_id(PartidaId(partida_id))
            franja = (
                await self._uow.rounds.find_by_id(partida.round_id) if partida is not None else None
            )
        if partida is None:
            raise PartidaNotFoundError("Group not found")
        # Mientras juega, en juego; entregada, retirado o no presentado, ya no
        estado = EstadoDelJuego.LIVE if jugador.card_status == _JUGANDO else EstadoDelJuego.FINAL
        return ClasificacionLeida(
            titulo=await self._nombre_del_torneo(partida.competition_id.value),
            subtitulo=subtitulo(vista.golf_course_name, hoyos),
            # El día de su franja
            dia=franja.round_date if franja is not None else None,
            estado=estado,
            contenido=TarjetaDelJugador(
                nombres=(jugador.name,),
                con_puntos=True,
                hoyos=hoyos,
            ),
            player_ids=(jugador.user_id,),
        )

    async def _nombre_del_torneo(self, torneo: UUID) -> str:
        async with self._uow:
            competicion = await self._uow.competitions.find_by_id(CompetitionId(torneo))
        if competicion is None:
            raise CompetitionNotFoundError("Competition not found")
        return competicion.name.value


def _dia(texto: str | None) -> date | None:
    try:
        return date.fromisoformat(texto) if texto else None
    except ValueError:
        return None
