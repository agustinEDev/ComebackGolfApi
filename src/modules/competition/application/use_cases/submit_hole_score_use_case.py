"""Caso de Uso: Registrar score de un hoyo."""

from collections.abc import Callable
from datetime import datetime

from src.modules.competition.application.dto.scoring_dto import (
    ScoringViewResponseDTO,
    SubmitHoleScoreBodyDTO,
)
from src.modules.competition.application.exceptions import (
    InvalidHoleNumberError,
    MatchNotFoundError,
    MatchNotScoringError,
    NotMatchPlayerError,
    NotYourMarkedPlayerError,
    PlayerWithdrawnError,
    RoundNotFoundError,
    ScoringNotOpenYetError,
)
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.competicion_en_juego import (
    exigir_competicion_en_juego,
    partido_no_anotable,
)
from src.modules.competition.application.services.decision_del_partido import (
    revisa_la_decision,
)
from src.modules.competition.application.services.match_opener import MatchOpener
from src.modules.competition.application.services.numero_del_icono import (
    jugadores_de,
    numeros_de,
)
from src.modules.competition.application.services.solicitudes_al_empezar import (
    CerradoAlEmpezar,
    avisar_de_lo_cerrado,
    cerrar_lo_pendiente,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.hole_score import MAX_HOLE, MIN_HOLE
from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.services.scoring_opening_service import (
    ScoringOpeningService,
)
from src.modules.competition.domain.services.scoring_service import ScoringService
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.match_id import MatchId
from src.modules.golf_course.domain.repositories.golf_course_repository import IGolfCourseRepository
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import InvalidUserIdError, UserId
from src.shared.domain.services.instante_utc import ahora_en_utc
from src.shared.domain.value_objects.match_format import MatchFormat


class SubmitHoleScoreUseCase:
    """Registra el score de un jugador en un hoyo especifico."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        user_repo: UserRepositoryInterface,
        scoring_service: ScoringService,
        golf_course_repo: IGolfCourseRepository | None = None,
        now: Callable[[], datetime] | None = None,
        actividad: CompetitionActivityPublisherInterface | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._uow = uow
        # El número del icono, en la misma transacción que el cambio (ADR-063)
        self._buzon = buzon
        self._user_repo = user_repo
        self._scoring_service = scoring_service
        self._gc_repo = golf_course_repo
        # El reloj del SERVIDOR decide si la anotacion ya abrio (BE #305), nunca
        # una hora que mande el cliente. Inyectable solo para poder probarlo
        self._now = now or ahora_en_utc
        # Los avisos de Actividad (BE-2); sin el, no se avisa. Si el golpe
        # arranca la competicion, las solicitudes que cierra se avisan al final
        self._actividad = AvisosDeActividad(actividad)
        self._por_avisar: list[tuple[Competition, CerradoAlEmpezar]] = []

    async def execute(
        self,
        match_id_str: str,
        hole_number: int,
        body: SubmitHoleScoreBodyDTO,
        user_id: UserId,
    ) -> ScoringViewResponseDTO:
        # El instante en que LLEGA la peticion, no el de despues de las consultas:
        # un golpe enviado antes de la hora de apertura no se acepta porque las
        # busquedas de ronda, competicion y campo hayan tardado lo suyo
        # (CodeRabbit, PR #307)
        """Anota el hoyo de quien llama y el de su marcado, si es el que le toca (BE #520)."""
        llegada = self._now()
        self._por_avisar = []

        async with self._uow:
            match_id = MatchId(match_id_str)
            match = await self._uow.matches.find_by_id(match_id)
            if not match:
                raise MatchNotFoundError(f"No existe partido con ID {match_id_str}")

            if match.find_player(user_id) is None:
                raise NotMatchPlayerError("No eres jugador de este partido")

            # Antes de abrir el partido, como lo de arriba: una petición fuera de
            # su asignación no abre nada ni guarda nada, tampoco su propio golpe
            marked_player_uid = self._quien_marca(match, user_id, body.marked_player_id)

            # Despues de saber que es suyo: abrir el partido bloquea su fila,
            # crea 36 filas y arranca la ronda, y eso no lo dispara alguien que
            # solo acerto el identificador. Ademas el rechazo de «aun no ha
            # abierto» lleva la hora, que tampoco es suya (BE #305)
            if not match.status.can_record_scores():
                match = await self._abre_si_toca(match, llegada)
            else:
                # Con la fila bloqueada para decidir qué está cerrado: si no, un
                # golpe del compañero que llega mientras él entrega la tarjeta
                # del bando la ve sin entregar y reescribe la bola ya validada
                # (revisión de la BE #377). Abrirlo ya la bloquea; y siempre
                # después de saber que es suyo, como al abrirlo (BE #305)
                bloqueado = await self._uow.matches.find_by_id_for_update(match.id)
                # Y lo que se decide, con lo que hay DESPUÉS del bloqueo: si
                # mientras esperaba lo terminaron, lo concedieron o lo borraron,
                # este golpe ya no entra (revisión de la BE #377)
                if bloqueado is None:
                    raise MatchNotFoundError(f"No existe partido con ID {match_id_str}")
                if not bloqueado.status.can_record_scores():
                    raise MatchNotScoringError(
                        f"Partido no esta en estado para scoring. Estado: {bloqueado.status.value}"
                    )
                match = bloqueado

            # Otra vez con el partido bloqueado: si lo retiraron (o lo
            # devolvieron) mientras este golpe esperaba, manda lo de ahora, no lo
            # leido antes (revisor sin contexto)
            marked_player_uid = self._quien_marca(match, user_id, body.marked_player_id)

            # El formato decide de quién es la tarjeta: en foursomes, del bando
            # (BE #377). Si el compañero la entregó, la bola ya no cambia
            round_entity = await self._uow.rounds.find_by_id(match.round_id)
            if not round_entity:
                raise RoundNotFoundError("La ronda asociada no existe")
            match_format = round_entity.match_format
            # Y con la competición en juego: un partido que se quedó abierto no se
            # sigue anotando con ella terminada, cancelada o reabierta (SB-03)
            exigir_competicion_en_juego(
                await self._uow.competitions.find_by_id(round_entity.competition_id),
                partido_no_anotable,
            )

            # Tras entregar tarjeta: own_score ignorado, marker_score sigue editable
            own_score_locked = match.has_submitted_scorecard(user_id, match_format)

            # Tarjeta del marcado entregada: marker_score ignorado, own_score sigue editable
            # Sin marcado no hay golpe de marcador que guardar (W21)
            marker_score_locked = marked_player_uid is None or match.has_submitted_scorecard(
                marked_player_uid, match_format
            )

            if not MIN_HOLE <= hole_number <= MAX_HOLE:
                raise InvalidHoleNumberError(f"Hoyo invalido: {hole_number}")

            # Omitir un score NO es mandarlo nulo (#301). Nulo es un hoyo
            # recogido —conceder, en match play—, y un campo que no viene es un
            # campo que el jugador no ha tocado. Aplicar los dos siempre dejaba
            # el hoyo del otro concedido sin que nadie lo concediera, y su fila
            # en MISMATCH si ya habia anotado su numero.
            #
            # Misma intencion que partida rapida —nulo no es lo mismo que ausente—
            # pero por el camino contrario: alli el score es obligatorio en el body
            # y omitirlo da un 422; aqui omitirlo es un 200 que no toca nada. NO
            # hacerlos obligatorios para "igualarlos": el frontend actual manda
            # los dos siempre, y cada anotacion pasaria a ser un 422
            own_score_recibido = "own_score" in body.model_fields_set
            marked_score_recibido = "marked_score" in body.model_fields_set

            if own_score_recibido and not own_score_locked:
                await self._update_own_scores(
                    match, match_id, hole_number, body, user_id, match_format
                )
            # `marker_score_locked` ya es True sin marcado: el `is not None` lo dice al tipo
            if marked_score_recibido and marked_player_uid is not None and not marker_score_locked:
                await self._update_marker_scores(
                    match, match_id, hole_number, body, marked_player_uid, match_format
                )
            await self._check_decided(match, match_id, match_format)
            # Lo que cada jugador tiene por anotar o validar ha cambiado; y si este golpe
            # la arrancó, lo de toda la competición (ADR-063), una vez
            arrancada = {u for _, cerrado in self._por_avisar for u in cerrado.numeros}
            await self._buzon.encola(numeros_de(jugadores_de([match]) | arrancada))

        # Ya guardado: si este golpe la arrancó, «tu solicitud se cerró sin plaza» y «no hubo plaza» (P3)
        for competicion, cerrado in self._por_avisar:
            await avisar_de_lo_cerrado(self._actividad, competicion, cerrado)

        # Return full scoring view
        from src.modules.competition.application.use_cases.get_scoring_view_use_case import (  # noqa: PLC0415
            GetScoringViewUseCase,
        )

        view_uc = GetScoringViewUseCase(
            self._uow, self._user_repo, self._scoring_service, self._gc_repo
        )
        return await view_uc.execute(match_id_str)

    @classmethod
    def _quien_marca(
        cls, match: Match, user_id: UserId, marked_player_id: str | None
    ) -> UserId | None:
        """
        El marcado de quien anota, si puede anotar: el retirado del fourball ni
        su bola ni la de nadie (W19). Se mira antes de abrir el partido y otra
        vez con él bloqueado. Sin marcado, nadie: solo su golpe (W21).
        """
        if user_id in match.withdrawn_player_ids:
            raise PlayerWithdrawnError()
        if marked_player_id is None:
            return None
        # Un golpe guardado sin red cuando el marcado aun jugaba y que llega
        # tras retirarle: su bola propia se guarda y la del retirado se ignora,
        # que ya no cuenta (code-review: antes se perdia entera)
        if any(str(uid) == marked_player_id for uid in match.withdrawn_player_ids):
            return None
        return cls._marked_player(match, user_id, marked_player_id)

    @staticmethod
    def _marked_player(match: Match, user_id: UserId, marked_player_id: str) -> UserId:
        """
        El jugador marcado, si es el que le toca marcar a quien anota (BE #520).

        Cada uno marca SOLO al que le asignó el sorteo de marcadores: sin esto
        uno se marcaba a sí mismo y validaba su propio hoyo, o pisaba lo que le
        había apuntado su marcador de verdad.

        :raises NotMatchPlayerError: si el marcado no juega este partido, o ni
            siquiera es un id (antes eso era un 500).
        :raises NotYourMarkedPlayerError: si juega, pero no le toca a él.
        """
        try:
            marked = UserId(marked_player_id)
        except InvalidUserIdError as e:
            raise NotMatchPlayerError("El jugador marcado no pertenece a este partido") from e
        if match.find_player(marked) is None:
            raise NotMatchPlayerError("El jugador marcado no pertenece a este partido")
        if not match.may_mark(user_id, marked):
            raise NotYourMarkedPlayerError()
        return marked

    async def _abre_si_toca(self, match: Match, llegada: datetime) -> Match:
        """
        Abre la anotacion del partido si ya es su hora, y devuelve el partido abierto.

        Un partido solo se podia anotar tras un START pulsado con cobertura. En
        un campo sin señal eso pierde vueltas enteras: nadie lo pulsa y todos los
        golpes vuelven rechazados. Ahora se abre solo a una hora fija segun la
        sesion de su ronda (BE #305), y lo que decide es la hora a la que el
        golpe LLEGA al servidor, asi que lo anotado sin cobertura entra bien.

        Lo que no abre nada sigue siendo un rechazo definitivo: un partido
        terminado, concedido o en walkover, una competicion que no esta en curso
        y una ronda sin fecha ni sesion —datos viejos— que solo abre con START.

        :raises ScoringNotOpenYetError: si el partido abre, pero mas tarde. Ese
            rechazo lo arregla esperar, y el movil tiene que conservar el golpe.
        :raises MatchNotScoringError: en cualquier otro caso.
        """
        no_se_puede = MatchNotScoringError(
            f"Partido no esta en estado para scoring. Estado: {match.status.value}"
        )
        if not match.status.can_start():
            raise no_se_puede

        round_entity = await self._uow.rounds.find_by_id(match.round_id)
        if not round_entity:
            raise no_se_puede

        competition = await self._uow.competitions.find_by_id(round_entity.competition_id)
        # Cerrada también vale: la competición está en juego en cuanto su primer
        # partido se puede anotar, y si nadie pulsó «Iniciar» la arranca el
        # primer golpe (BE #375). Reabierta o sin cerrar, no está lista
        competition = exigir_competicion_en_juego(competition, lambda _: no_se_puede)

        # La hora es la LOCAL del campo donde se juega esa ronda, no la de la
        # competicion: una competicion puede jugarse en campos de husos
        # distintos. Un campo sin coordenadas no tiene zona, y entonces no hay
        # apertura automatica: ese partido solo se abre con START, y la pantalla
        # de la competicion lo avisa (BE #305)
        golf_course = (
            await self._gc_repo.find_by_id(round_entity.golf_course_id) if self._gc_repo else None
        )
        opens_at = ScoringOpeningService.opens_at(
            round_entity.round_date,
            round_entity.session_type,
            golf_course.timezone if golf_course else None,
        )
        if opens_at is None:
            raise no_se_puede
        if llegada < opens_at:
            raise ScoringNotOpenYetError(
                f"La anotacion de este partido abre a las {opens_at.isoformat()}",
                opens_at=opens_at,
            )

        if not competition.is_in_progress():
            cerrado = await self._arranca_la_competicion(competition.id, no_se_puede)
            self._por_avisar.append((competition, cerrado))

        # Con la fila bloqueada, y releyendo el estado: dos jugadores pueden
        # mandar su primer golpe a la vez, y abrirlo dos veces duplicaria los 18
        # hoyos de cada jugador —`add_many` no deduplica—. El segundo se
        # encuentra el partido ya abierto y solo anota lo suyo
        bloqueado = await self._uow.matches.find_by_id_for_update(match.id)
        if bloqueado is None:
            raise no_se_puede
        if bloqueado.status.can_record_scores():
            return bloqueado
        # Y si en ese rato lo concedieron o lo terminaron, tampoco se abre: sin
        # esto, `match.start()` reventaria con un 500 en vez del 409 de siempre
        if not bloqueado.status.can_start():
            raise no_se_puede

        await MatchOpener.open(bloqueado, round_entity, self._uow)
        await self._uow.matches.update(bloqueado)
        await self._uow.rounds.update(round_entity)
        return bloqueado

    async def _arranca_la_competicion(
        self, competition_id: CompetitionId, no_se_puede: MatchNotScoringError
    ) -> CerradoAlEmpezar:
        """Pone la competición en juego con su fila bloqueada (BE #375).

        Dos primeros golpes a la vez la arrancarían dos veces: el segundo espera
        el bloqueo y se la encuentra ya en juego. Si entre medias la reabrieron,
        ya no está lista y el golpe se rechaza como siempre.
        """
        competition = await self._uow.competitions.find_by_id_for_update(competition_id)
        if competition is None:
            raise no_se_puede
        if competition.is_in_progress():
            return CerradoAlEmpezar()
        if competition.status != CompetitionStatus.CLOSED:
            raise no_se_puede
        competition.start()
        await self._uow.competitions.update(competition)
        # Empezar, como iniciarla a mano, cierra lo pendiente (solicitudes e
        # invitaciones en espera), y lo devuelve para avisar ya guardado (BE-2, P3)
        return await cerrar_lo_pendiente(self._uow, competition)

    async def _update_own_scores(
        self,
        match: Match,
        match_id: MatchId,
        hole_number: int,
        body: SubmitHoleScoreBodyDTO,
        user_id: UserId,
        match_format: MatchFormat,
    ) -> None:
        """Actualiza own_score para los jugadores afectados."""
        affected_own_ids = self._scoring_service.get_affected_player_ids(
            match.team_a_players, match.team_b_players, user_id, match_format
        )
        for pid in affected_own_ids:
            hs = await self._uow.hole_scores.find_one(match_id, hole_number, pid)
            if hs:
                hs.set_own_score(body.own_score)
                hs.recalculate_validation()
                await self._uow.hole_scores.update(hs)

    async def _update_marker_scores(
        self,
        match: Match,
        match_id: MatchId,
        hole_number: int,
        body: SubmitHoleScoreBodyDTO,
        marked_player_id: UserId,
        match_format: MatchFormat,
    ) -> None:
        """Actualiza marker_score para los jugadores marcados afectados."""
        affected_marked_ids = self._scoring_service.get_affected_marked_player_ids(
            match.team_a_players, match.team_b_players, marked_player_id, match_format
        )
        for pid in affected_marked_ids:
            hs = await self._uow.hole_scores.find_one(match_id, hole_number, pid)
            if hs:
                hs.set_marker_score(body.marked_score)
                hs.recalculate_validation()
                await self._uow.hole_scores.update(hs)

    async def _check_decided(
        self, match: Match, match_id: MatchId, match_format: MatchFormat
    ) -> None:
        """La decision, revisada tras cada golpe (`revisa_la_decision`)."""
        if await revisa_la_decision(self._uow, self._scoring_service, match, match_format):
            await self._uow.matches.update(match)
