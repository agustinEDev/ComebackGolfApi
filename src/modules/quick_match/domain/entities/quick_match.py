"""
QuickMatch Entity (Aggregate Root) - Representa una partida informal entre amigos.

Permite jugar una ronda sin crear un torneo completo. Desacoplada del aggregate
Competition; reutiliza Value Objects y el motor de calculo de scoring del modulo
competition por composicion, no por herencia ni acoplamiento de persistencia.
"""

from collections.abc import Collection
from datetime import datetime, timedelta
from uuid import UUID

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.services.playing_handicap_calculator import ALLOWED_ALLOWANCE_PERCENTAGES
from src.shared.domain.services.texto_limpio import limpia_texto
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.play_mode import PlayMode
from src.shared.domain.value_objects.scoring_format import ScoringFormat

from ..exceptions.quick_match_violations import (
    CreatorCannotBeRemovedViolation,
    DuplicateParticipantViolation,
    IncompleteRosterViolation,
    InvalidAllowanceViolation,
    InvalidQuickMatchFormatViolation,
    InvalidQuickMatchStatusViolation,
    InvalidScorerConfigurationViolation,
    InvalidTeamAssignmentViolation,
    NotQuickMatchParticipantViolation,
    ParticipantsWithoutTeamViolation,
    QuickMatchFullViolation,
    QuickMatchNotCompletedViolation,
    ReopenedQuickMatchCannotBeCancelledViolation,
    ReopenLimitReachedViolation,
    ReopenWindowClosedViolation,
    SlotClaimWindowClosedViolation,
    SlotNotAvailableViolation,
    SlotNotClaimedViolation,
    UnconfirmedSlotViolation,
)
from ..value_objects.participant_id import ParticipantId
from ..value_objects.quick_match_id import QuickMatchId
from ..value_objects.quick_match_participant import QuickMatchParticipant
from ..value_objects.quick_match_status import QuickMatchStatus

MAX_SCORERS = 4
MAX_NAME_LENGTH = 100
MAX_FREE_PLAY_PLAYERS = 4
# El creador puede reabrir una partida terminada durante 7x24 h desde que la
# terminó la última vez, con el reloj de la aplicación (API #146, ADR-065)
REOPEN_WINDOW = timedelta(days=7)
# Y como mucho 3 veces en total (decisión del dueño, 8 dic 2026)
MAX_REOPENS = 3
# Un hueco reservado se ocupa (o se libera) hasta 48 h después de terminarla, con el
# reloj de la aplicación: un plazo propio, que ya no sigue al de reabrir (decisión del
# dueño, 12 dic 2026; ADR-066)
SLOT_CLAIM_WINDOW = timedelta(hours=48)


class QuickMatch:
    """
    Entidad QuickMatch (Aggregate Root) - Partida rapida entre amigos.

    Gestiona:
    - Alta/baja de participantes (registrados o invitados) mientras esta PENDING
    - Inicio (roster completo + configuracion de anotadores) y finalizacion
    - Invariantes de capacidad por formato (SINGLES 1v1, FOURBALL/FOURSOMES 2v2)

    Invariantes:
    - El participante del creador siempre existe y nunca puede ser eliminado
    - Solo PENDING permite añadir/quitar participantes
    - start() exige el roster exacto del formato y una configuracion de anotadores valida
    - scorer_ids es siempre un subconjunto de participantes registrados que incluye al creador
    """

    def __init__(
        self,
        id: QuickMatchId,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        match_format: MatchFormat | None,
        status: QuickMatchStatus,
        participants: list[QuickMatchParticipant],
        name: str | None = None,
        scoring_format: ScoringFormat | None = None,
        allowance_percentage: int | None = None,
        play_mode: PlayMode = PlayMode.HANDICAP,
        scorer_ids: list[ParticipantId] | None = None,
        hidden_by_participant_ids: list[ParticipantId] | None = None,
        stats_excluded_by_participant_ids: list[ParticipantId] | None = None,
        removed_by_creator_ids: list[ParticipantId] | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        reopened_at: datetime | None = None,
        reopen_count: int = 0,
        from_wizard: bool = False,
    ):
        self._validate_format(match_format, scoring_format)
        self._validate_allowance(allowance_percentage)
        self._id = id
        self._creator_id = creator_id
        self._golf_course_id = golf_course_id
        self._match_format = match_format
        self._scoring_format = scoring_format
        self._allowance_percentage = allowance_percentage
        self._play_mode = play_mode
        self._status = status
        self._participants = list(participants)
        self._name = self._validate_name(name)
        self._scorer_ids = list(scorer_ids) if scorer_ids else []
        self._hidden_by_participant_ids = (
            list(hidden_by_participant_ids) if hidden_by_participant_ids else []
        )
        self._stats_excluded_by_participant_ids = (
            list(stats_excluded_by_participant_ids) if stats_excluded_by_participant_ids else []
        )
        # A quienes quitó el creador: con el enlace de invitación no vuelven; si él les
        # vuelve a añadir, sí (Agustín, 10 dic 2026)
        self._removed_by_creator_ids = list(removed_by_creator_ids or [])
        self._created_at = created_at or ahora_utc_sin_zona()
        self._updated_at = updated_at or ahora_utc_sin_zona()
        # Cuándo empezó, para cerrarla sola; las de antes de guardarlo no lo tienen
        self._started_at = started_at
        # Cuándo se terminó la última vez (la ventana para reabrirla) y cuándo se
        # reabrió la última vez (el plazo del cierre automático), API #146
        self._finished_at = finished_at
        self._reopened_at = reopened_at
        self._reopen_count = reopen_count
        # La guardó el asistente sin empezar para invitar por WhatsApp (ADR-067): no sale en
        # «Mis partidas» hasta empezar y, abandonada, se borra a las 24 h
        self._from_wizard = from_wizard

    @staticmethod
    def _validate_format(
        match_format: MatchFormat | None, scoring_format: ScoringFormat | None
    ) -> None:
        """Exige exactamente uno de match_format (Ryder Cup) o scoring_format (partido libre)."""
        if (match_format is None) == (scoring_format is None):
            raise InvalidQuickMatchFormatViolation(
                "Exactly one of match_format or scoring_format must be provided."
            )

    @staticmethod
    def _validate_allowance(allowance_percentage: int | None) -> None:
        """Si se personaliza, debe ser 50-100 en incrementos de 5 (igual que Round)."""
        if (
            allowance_percentage is not None
            and allowance_percentage not in ALLOWED_ALLOWANCE_PERCENTAGES
        ):
            raise InvalidAllowanceViolation(
                f"allowance_percentage must be one of {sorted(ALLOWED_ALLOWANCE_PERCENTAGES)}, "
                f"got {allowance_percentage}."
            )

    @staticmethod
    def _validate_name(name: str | None) -> str | None:
        """
        Nombre libre y opcional para diferenciar partidas (sin normalizar mayusculas), limpio
        como el de un torneo: sin etiquetas ni invisibles (`limpia_texto`).
        """
        if name is None:
            return None
        trimmed = limpia_texto(name)
        if not trimmed:
            return None
        if len(trimmed) > MAX_NAME_LENGTH:
            raise ValueError(f"Quick match name cannot exceed {MAX_NAME_LENGTH} characters.")
        return trimmed

    # ===========================================
    # FACTORY METHODS
    # ===========================================

    @classmethod
    def create(
        cls,
        id: QuickMatchId,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        match_format: MatchFormat | None = None,
        scoring_format: ScoringFormat | None = None,
        name: str | None = None,
        allowance_percentage: int | None = None,
        play_mode: PlayMode = PlayMode.HANDICAP,
        creator_tee_color: TeeColor | None = None,
        creator_tee_gender: Gender | None = None,
        from_wizard: bool = False,
    ) -> "QuickMatch":
        """
        Factory method: crea una partida rapida con el creador como primer participante.

        Exactamente uno de match_format (Ryder Cup, por equipos) o scoring_format
        (partido libre, todos contra todos) debe indicarse. allowance_percentage
        personalizado debe ser 50-100 en incrementos de 5; si se omite, se usa el
        default WHS del formato (ver get_effective_allowance()).

        play_mode decide si se aplican handicaps: SCRATCH juega a golpes brutos
        (nadie recibe golpes, en cualquier formato) y HANDICAP —el default— aplica
        el reparto WHS. Es el mismo Value Object que usa `Competition.play_mode`.
        """
        now = ahora_utc_sin_zona()
        uses_teams = match_format is not None and match_format != MatchFormat.SINGLES
        creator_team = "A" if uses_teams else None
        creator_participant = QuickMatchParticipant.for_user(
            creator_id,
            team=creator_team,
            tee_color=creator_tee_color,
            tee_gender=creator_tee_gender,
        )

        quick_match = cls(
            id=id,
            creator_id=creator_id,
            golf_course_id=golf_course_id,
            match_format=match_format,
            scoring_format=scoring_format,
            allowance_percentage=allowance_percentage,
            play_mode=play_mode,
            status=QuickMatchStatus.PENDING,
            participants=[creator_participant],
            name=name,
            created_at=now,
            updated_at=now,
            from_wizard=from_wizard,
        )

        return quick_match

    @classmethod
    def reconstruct(
        cls,
        id: QuickMatchId,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        match_format: MatchFormat | None,
        status: QuickMatchStatus,
        participants: list[QuickMatchParticipant],
        name: str | None = None,
        scoring_format: ScoringFormat | None = None,
        allowance_percentage: int | None = None,
        play_mode: PlayMode = PlayMode.HANDICAP,
        scorer_ids: list[ParticipantId] | None = None,
        hidden_by_participant_ids: list[ParticipantId] | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        reopened_at: datetime | None = None,
        reopen_count: int = 0,
        from_wizard: bool = False,
    ) -> "QuickMatch":
        """Reconstruye una partida rapida desde la base de datos."""
        return cls(
            id=id,
            creator_id=creator_id,
            golf_course_id=golf_course_id,
            match_format=match_format,
            scoring_format=scoring_format,
            allowance_percentage=allowance_percentage,
            play_mode=play_mode,
            status=status,
            participants=participants,
            name=name,
            scorer_ids=scorer_ids,
            hidden_by_participant_ids=hidden_by_participant_ids,
            created_at=created_at,
            updated_at=updated_at,
            started_at=started_at,
            finished_at=finished_at,
            reopened_at=reopened_at,
            reopen_count=reopen_count,
            from_wizard=from_wizard,
        )

    # ===========================================
    # PROPERTIES (Encapsulacion — solo lectura)
    # ===========================================

    @property
    def id(self) -> QuickMatchId:
        return self._id

    @property
    def creator_id(self) -> UserId:
        return self._creator_id

    @property
    def creator_participant_id(self) -> ParticipantId:
        """Derivado de creator_id — no se persiste como columna propia."""
        return ParticipantId(self._creator_id.value)

    @property
    def golf_course_id(self) -> GolfCourseId:
        return self._golf_course_id

    @property
    def match_format(self) -> MatchFormat | None:
        return self._match_format

    @property
    def scoring_format(self) -> ScoringFormat | None:
        return self._scoring_format

    @property
    def allowance_percentage(self) -> int | None:
        """Allowance personalizado (50-100); None si se usa el default WHS del formato."""
        return self._allowance_percentage

    @property
    def play_mode(self) -> PlayMode:
        """SCRATCH (golpes brutos) o HANDICAP (reparto WHS). Default HANDICAP."""
        return self._play_mode

    def uses_handicap(self) -> bool:
        """Si esta partida reparte golpes de handicap (SCRATCH no reparte nada)."""
        return self._play_mode.allows_handicap()

    def allows_picked_up_holes(self) -> bool:
        """
        Si en esta partida se puede anotar una raya (hoyo recogido sin acabar).

        En MEDAL no: el stroke play exige embocar en todos los hoyos, y quien no
        lo hace no entrega tarjeta. Anotar ahi una raya seria dar por buena una
        vuelta que en un torneo no existe.

        En Stableford si —recoger cuando ya no se puntua es lo normal, y vale
        cero puntos— y en match play tambien, donde recoger es conceder el hoyo.
        """
        return self._scoring_format != ScoringFormat.MEDAL

    def get_effective_allowance(self) -> int:
        """
        Porcentaje de allowance efectivo para el Playing Handicap.

        Si se configuro un allowance_percentage personalizado, lo retorna. Si no,
        el default WHS: SINGLES 100% (match play), FOURBALL 90%, FOURSOMES 50%,
        partido libre (MEDAL/STABLEFORD, stroke play) 95%.
        """
        if self._allowance_percentage is not None:
            return self._allowance_percentage

        # Lo saben los formatos (#165): MatchFormat en match play, ScoringFormat en
        # el partido libre. Exactamente uno de los dos (_validate_format)
        if self._match_format is not None:
            return self._match_format.default_allowance
        if self._scoring_format is not None:
            return self._scoring_format.default_allowance
        # No puede pasar: _validate_format exige uno de los dos al crear la partida
        raise ValueError("Una partida rápida necesita match_format o scoring_format")

    @property
    def name(self) -> str | None:
        return self._name

    @property
    def status(self) -> QuickMatchStatus:
        return self._status

    @property
    def participants(self) -> list[QuickMatchParticipant]:
        return list(self._participants)

    @property
    def scorer_ids(self) -> list[ParticipantId]:
        return list(self._scorer_ids)

    @property
    def hidden_by_participant_ids(self) -> list[ParticipantId]:
        """Participantes que han ocultado esta partida de su propio historial."""
        return list(self._hidden_by_participant_ids)

    @property
    def stats_excluded_by_participant_ids(self) -> list[ParticipantId]:
        """
        Participantes que han dejado esta partida fuera de SUS estadisticas.

        Distinto de `hidden_by_participant_ids`: la partida se sigue viendo en
        su historial, solo que no cuenta. Antes las dos cosas eran una sola
        marca y el mismo boton hacia ambas (BE #242).
        """
        return list(self._stats_excluded_by_participant_ids)

    @property
    def created_at(self) -> datetime:
        return self._created_at

    @property
    def started_at(self) -> datetime | None:
        return self._started_at

    @property
    def played_at(self) -> datetime:
        """
        Cuando se jugo: al empezar, no al crearla, que puede ser dias antes
        (Agustin, 24 oct 2026). Sin empezar, cuando se creo.
        """
        return self._started_at or self._created_at

    @property
    def updated_at(self) -> datetime:
        return self._updated_at

    @property
    def finished_at(self) -> datetime | None:
        """Cuándo se terminó la última vez; None si no está terminada o es de antes."""
        return self._finished_at

    @property
    def reopened_at(self) -> datetime | None:
        """Cuándo se reabrió la última vez; None si nunca se reabrió."""
        return self._reopened_at

    @property
    def from_wizard(self) -> bool:
        """Si la guardó el asistente sin empezar, para invitar por WhatsApp (ADR-067)."""
        return self._from_wizard

    @property
    def reopen_count(self) -> int:
        """Cuántas veces se ha reabierto."""
        return self._reopen_count

    @property
    def reopens_left(self) -> int:
        """Cuántas veces más se puede reabrir (de las `MAX_REOPENS`)."""
        return max(MAX_REOPENS - self._reopen_count, 0)

    @property
    def reopen_deadline(self) -> datetime | None:
        """
        Hasta cuándo se puede reabrir: 7x24 h desde el último fin. Sin fin guardado
        (no terminada, o terminada antes de guardarlo) no hay plazo.
        """
        if self._status != QuickMatchStatus.COMPLETED or self._finished_at is None:
            return None
        return self._finished_at + REOPEN_WINDOW

    def _is_reopened(self) -> bool:
        """En juego tras reabrirla: no se cancela (se termina)."""
        return self._status.is_in_progress() and self._reopened_at is not None

    def can_be_cancelled(self) -> bool:
        """Si `cancel()` la aceptaría: pendiente o en juego, y no reabierta."""
        return self._status.can_transition_to(QuickMatchStatus.CANCELLED) and not (
            self._is_reopened()
        )

    def is_still_finished_as(self, finished_at: datetime | None) -> bool:
        """
        Si sigue terminada con ese mismo fin: la «versión» con la que publica quien
        leyó la partida terminada (API #146). Reabierta entretanto, no; terminada otra
        vez, tampoco: su fin es otro, y publica quien la terminó.
        """
        return self._status == QuickMatchStatus.COMPLETED and self._finished_at == finished_at

    def can_be_reopened_at(self, now: datetime) -> bool:
        """Si en `now` sigue terminada, dentro de su ventana (inclusiva) y con reaperturas."""
        plazo = self.reopen_deadline
        return plazo is not None and now <= plazo and self.reopens_left > 0

    # ===========================================
    # METODOS DE CONSULTA (QUERIES)
    # ===========================================

    def is_participant(self, participant_id: ParticipantId) -> bool:
        return any(p.participant_id == participant_id for p in self._participants)

    def find_participant(self, participant_id: ParticipantId) -> QuickMatchParticipant | None:
        for p in self._participants:
            if p.participant_id == participant_id:
                return p
        return None

    def is_scorer(self, participant_id: ParticipantId) -> bool:
        return participant_id in self._scorer_ids

    def active_scorer_ids(self) -> list[ParticipantId]:
        """
        Los anotadores que siguen viendo la partida: sin quien la tiró a su papelera (una
        reabierta vuelve a estar en juego, pero para él ya no existe). Lo que cubría pasa a
        los demás en el reparto. Sin nadie en la papelera, `scorer_ids` tal cual; y fuera
        de juego, también (una terminada se pinta como se anotó). El creador nunca sale:
        el reparto lo exige, y en juego no puede tenerla en su papelera.
        """
        if not self._status.is_in_progress():
            return list(self._scorer_ids)
        return [
            s
            for s in self._scorer_ids
            if s == self.creator_participant_id or s not in self._hidden_by_participant_ids
        ]

    def is_hidden_for(self, participant_id: ParticipantId) -> bool:
        return participant_id in self._hidden_by_participant_ids

    def is_stats_excluded_for(self, participant_id: ParticipantId) -> bool:
        return participant_id in self._stats_excluded_by_participant_ids

    def capacity(self) -> int:
        """Numero maximo de jugadores admitidos por el formato."""
        if self._match_format is not None:
            return self._match_format.players_per_team() * 2
        return MAX_FREE_PLAY_PLAYERS

    def free_places(self) -> int:
        """Los huecos que quedan hasta la capacidad del formato."""
        return max(self.capacity() - len(self._participants), 0)

    def is_roster_complete(self) -> bool:
        """
        Match play (Ryder Cup): exige el roster exacto de la capacidad del formato.
        Partido libre: cualquier roster es valido para empezar (1 a 4, incluido solo
        el creador), no hace falta llenar hasta el maximo.
        """
        if self._match_format is not None:
            return len(self._participants) == self.capacity()
        return True

    def registered_participants(self) -> list[QuickMatchParticipant]:
        return [p for p in self._participants if not p.is_guest]

    def team_rosters(self) -> tuple[set[ParticipantId], set[ParticipantId]] | None:
        """
        Deriva los dos bandos (A y B) de participantes para el calculo de standing.

        Reutiliza la misma convencion de asignacion de equipo que `add_participant()`:
        en formatos que usan equipos (FOURBALL/FOURSOMES), el campo `team` de cada
        participante decide el bando. En SINGLES (que no usa el campo `team`, ver
        `add_participant`) los dos unicos participantes son cada bando por convencion.

        Devuelve `None` si no hay exactamente dos bandos no vacios resolubles (por
        ejemplo, con menos de 2 participantes, o un FOURBALL/FOURSOMES incompleto
        con ambos participantes aun en el mismo equipo).
        """
        if self._match_format == MatchFormat.SINGLES:
            if len(self._participants) != 2:  # noqa: PLR2004
                return None
            return (
                {self._participants[0].participant_id},
                {self._participants[1].participant_id},
            )

        if self._match_format is None:
            return None

        team_a_ids = {p.participant_id for p in self._participants if p.team == "A"}
        team_b_ids = {p.participant_id for p in self._participants if p.team == "B"}

        if not team_a_ids or not team_b_ids:
            return None

        return team_a_ids, team_b_ids

    def _team_count(self, team: str) -> int:
        return sum(1 for p in self._participants if p.team == team)

    def uses_teams(self) -> bool:
        """Si es por parejas (Fourball o Foursomes): cada jugador va en el A o en el B."""
        return self._match_format is not None and self._match_format != MatchFormat.SINGLES

    def participants_without_team(self) -> list[ParticipantId]:
        """
        En una por parejas, quienes entraron con el enlace y esperan a que el creador les
        ponga equipo (ADR-066). En las demás, nadie: ahí no hay equipos.
        """
        if not self.uses_teams():
            return []
        return [p.participant_id for p in self._participants if p.team is None]

    # ===========================================
    # METODOS DE COMANDO (CAMBIOS DE ESTADO)
    # ===========================================

    def add_participant(self, participant: QuickMatchParticipant) -> None:
        """Añade un participante (registrado o invitado) mientras la partida esta PENDING."""
        if not self._status.is_pending():
            raise InvalidQuickMatchStatusViolation(
                f"Cannot add participants to a quick match in status {self._status.value}."
            )

        if self.is_participant(participant.participant_id):
            raise DuplicateParticipantViolation(
                f"{participant.participant_id} is already a participant of this quick match."
            )

        if len(self._participants) >= self.capacity():
            raise QuickMatchFullViolation(
                f"Quick match already has the maximum of {self.capacity()} participants."
            )

        team = participant.team
        # Sin equipos: partido libre o individual. Con la condicion escrita
        # sobre el atributo, mypy sabe en el `else` que hay formato
        if self._match_format is None or self._match_format == MatchFormat.SINGLES:
            if team is not None:
                raise InvalidTeamAssignmentViolation("This quick match format does not use teams.")
        else:
            if team not in ("A", "B"):
                raise InvalidTeamAssignmentViolation("team must be 'A' or 'B' for this format.")
            if self._team_count(team) >= self._match_format.players_per_team():
                raise QuickMatchFullViolation(f"Team {team} is already full.")

        now = ahora_utc_sin_zona()
        # Reasignar (no `.append()` in-place) para que SQLAlchemy detecte el cambio
        # en la columna JSONB `participants` al hacer flush/commit.
        self._participants = [*self._participants, participant]
        # Si el creador le había quitado, al añadirle otra vez se olvida (ADR-066)
        if participant.participant_id in self._removed_by_creator_ids:
            self._removed_by_creator_ids = [
                i for i in self._removed_by_creator_ids if i != participant.participant_id
            ]
        self._updated_at = now

    def prepare_slot(self, participant_id: ParticipantId, team: str | None = None) -> None:
        """
        Un sitio preparado para un invitado por WhatsApp, sin nombre ni barra (ADR-067): se
        añade como cualquier participante (sin empezar, con su plaza y su equipo).
        """
        self.add_participant(QuickMatchParticipant.prepared_slot(participant_id, team))

    def confirm_slot(
        self,
        participant_id: ParticipantId,
        first_name: str,
        last_name: str | None,
        tee_color: TeeColor,
        tee_gender: Gender | None,
        team: str | None = None,
    ) -> None:
        """
        Le pone nombre, apellidos y barra a un hueco libre (el sitio preparado, al «Añadir y
        enviar»; ADR-067), sin empezar. Con `team` en una por parejas, en ese equipo si cabe.

        Raises:
            InvalidQuickMatchStatusViolation: Si ya empezó
            SlotNotAvailableViolation: Si no es un hueco libre
            QuickMatchFullViolation: Si su equipo nuevo está lleno
            ValueError: Si el nombre se queda vacío al limpiarlo
        """
        if not self._status.is_pending():
            raise InvalidQuickMatchStatusViolation(
                f"Cannot confirm a slot in a quick match in status {self._status.value}."
            )
        hueco = self.find_participant(participant_id)
        if hueco is None or not hueco.is_open_slot:
            raise SlotNotAvailableViolation("This reserved slot is not available.")
        if team is not None and not self.uses_teams():
            raise InvalidTeamAssignmentViolation("This quick match format does not use teams.")
        equipo = team if team is not None else hueco.team
        if self.uses_teams() and self._match_format is not None and equipo != hueco.team:
            if equipo not in ("A", "B"):
                raise InvalidTeamAssignmentViolation("team must be 'A' or 'B' for this format.")
            if self._team_count(equipo) >= self._match_format.players_per_team():
                raise QuickMatchFullViolation(f"Team {equipo} is already full.")
        confirmado = hueco.confirmed(first_name, last_name, tee_color, tee_gender, equipo)
        self._participants = [
            confirmado if p.participant_id == participant_id else p for p in self._participants
        ]
        self._updated_at = ahora_utc_sin_zona()

    def assign_team(self, participant_id: ParticipantId, team: str) -> None:
        """
        El creador pone (o cambia) el equipo de un participante en una partida por
        parejas, mientras está PENDING y si en ese equipo cabe (ADR-066).
        """
        if not self.uses_teams() or self._match_format is None:
            raise InvalidTeamAssignmentViolation("This quick match format does not use teams.")
        if team not in ("A", "B"):
            raise InvalidTeamAssignmentViolation("team must be 'A' or 'B' for this format.")
        if not self._status.is_pending():
            raise InvalidQuickMatchStatusViolation(
                f"Cannot change teams in a quick match in status {self._status.value}."
            )
        participant = self.find_participant(participant_id)
        if participant is None:
            raise NotQuickMatchParticipantViolation(
                f"{participant_id} is not a participant of this quick match."
            )
        if participant.team == team:
            return
        if self._team_count(team) >= self._match_format.players_per_team():
            raise QuickMatchFullViolation(f"Team {team} is already full.")
        self._participants = [
            p.with_team(team) if p.participant_id == participant_id else p
            for p in self._participants
        ]
        self._updated_at = ahora_utc_sin_zona()

    def was_removed_by_creator(self, participant_id: ParticipantId) -> bool:
        """Si el creador le quitó (y no le ha vuelto a añadir): el enlace no le deja volver."""
        return participant_id in self._removed_by_creator_ids

    # ===========================================
    # HUECOS RESERVADOS PARA EL ENLACE (ADR-066)
    # ===========================================

    def claimer_of_slot(self, slot_id: ParticipantId) -> QuickMatchParticipant | None:
        """Quien ocupó ese hueco reservado (por el id que tenía el invitado), si alguien."""
        return next(
            (
                p
                for p in self._participants
                if p.claimed_slot is not None and p.claimed_slot.slot_id == slot_id
            ),
            None,
        )

    def slot_released_from(self, user_id: UserId) -> QuickMatchParticipant | None:
        """El hueco que el creador liberó a esa cuenta, si sigue libre de otra (ADR-066)."""
        return next(
            (
                p
                for p in self._participants
                if p.released_claim is not None and p.released_claim.user_id == user_id
            ),
            None,
        )

    def claimed_slot_ids(self) -> list[ParticipantId]:
        """Quienes ocuparon un hueco reservado: si anotan, solo se anotan a sí mismos."""
        return [p.participant_id for p in self._participants if p.claimed_slot is not None]

    def open_slots(self) -> list[QuickMatchParticipant]:
        """Los huecos reservados que nadie ha ocupado, en su orden."""
        return [p for p in self._participants if p.is_open_slot]

    @property
    def slot_claim_deadline(self) -> datetime | None:
        """
        Hasta cuándo se ocupa o se libera un hueco de la terminada: 48 h desde el último fin
        (`SLOT_CLAIM_WINDOW`). Ninguno sin terminar (se puede siempre), sin fin guardado, o
        sin huecos: ni libres que ocupar ni ocupados que liberar.
        """
        if self._status != QuickMatchStatus.COMPLETED or self._finished_at is None:
            return None
        if not self.open_slots() and not self.claimed_slot_ids():
            return None
        return self._finished_at + SLOT_CLAIM_WINDOW

    def released_slot_ids(self, now: datetime) -> set[ParticipantId]:
        """
        Los huecos que volvieron a quedar libres tras ocuparlos alguien (liberado, quitado o
        porque se fue) y que en `now` se pueden volver a ocupar (la ventana de ocupar y
        liberar): a los que el creador puede mandar otro enlace (ADR-067).
        Cancelada o terminada fuera de plazo, ninguno.
        """
        if not self.slots_claimable_at(now):
            return set()
        return {p.participant_id for p in self._participants if p.quedo_libre_tras_ocuparse}

    def slots_claimable_at(self, now: datetime) -> bool:
        """
        Si en `now` un hueco reservado se puede ocupar (o liberar): sin empezar, en juego,
        o terminada dentro de las 48 h (`slot_claim_deadline`). Cancelada, no.
        """
        if self._status.is_pending() or self._status.is_in_progress():
            return True
        plazo = self.slot_claim_deadline
        return plazo is not None and now <= plazo

    def claim_slot(
        self,
        slot_id: ParticipantId,
        user_id: UserId,
        link_id: UUID,
        now: datetime,
        last_hole: int = 0,
        covered_by: ParticipantId | None = None,
    ) -> None:
        """
        Esa cuenta ocupa el hueco: entra en su sitio, con su equipo y la barra del hueco (la
        que le puso el creador: fija, ADR-067).
        Empezada, juega con el índice del hueco (el fijado al empezar) y anota ella: el
        reparto deja de cubrirla. Quién puede (el enlace, los bloqueos) lo decide quien llama.
        """
        if not self.slots_claimable_at(now):
            raise SlotClaimWindowClosedViolation(
                f"Reserved slots cannot be claimed in this quick match ({self._status.value})."
            )
        nuevo = ParticipantId(user_id.value)
        if self.is_participant(nuevo):
            raise DuplicateParticipantViolation(f"{nuevo} is already a participant.")
        hueco = self.find_participant(slot_id)
        # Un sitio preparado no vale hasta tener nombre y barra (ADR-067)
        if hueco is None or not hueco.is_open_slot or hueco.prepared:
            raise SlotNotAvailableViolation("This reserved slot is not available.")
        empezada = not self._status.is_pending()
        ocupado = hueco.claimed_by(
            user_id,
            link_id,
            keep_handicap=empezada,
            claimed_at=now,
            max_hole=last_hole,
            covered_by=covered_by,
        )
        self._participants = [
            ocupado if p.participant_id == slot_id else p for p in self._participants
        ]
        # En juego: anota él. Terminada, no: el reparto de una cerrada no cambia
        if self._status.is_in_progress():
            self._scorer_ids = self._suma_a_los_que_ocuparon(self._scorer_ids)
        self._updated_at = ahora_utc_sin_zona()

    def release_slot(
        self, participant_id: ParticipantId, now: datetime, last_hole: int = 0
    ) -> UserId:
        """
        El creador libera el hueco que ocupó una cuenta: vuelve el invitado, con lo anotado,
        y quien lo ocupó sale quitado por el creador (el enlace no le deja volver). Devuelve
        su cuenta.
        """
        ocupado = self.find_participant(participant_id)
        if ocupado is None or ocupado.claimed_slot is None or ocupado.user_id is None:
            raise SlotNotClaimedViolation(f"{participant_id} did not claim a reserved slot.")
        if not self.slots_claimable_at(now):
            raise SlotClaimWindowClosedViolation(
                f"Reserved slots cannot be released in this quick match ({self._status.value})."
            )
        self._vuelve_el_hueco(ocupado, by_creator=True, released_at=now, last_hole=last_hole)
        self._updated_at = ahora_utc_sin_zona()
        return ocupado.user_id

    def _vuelve_el_hueco(
        self,
        ocupado: QuickMatchParticipant,
        by_creator: bool,
        released_at: datetime | None = None,
        last_hole: int = 0,
    ) -> None:
        """
        Quien ocupaba el hueco sale y vuelve el invitado, con su id (lo anotado lo pasa
        quien llama). Fuera de los anotadores y de sus marcas; si le quitó el creador, se
        recuerda (el enlace no le deja volver).
        """
        quien = ocupado.participant_id
        vuelve = ocupado.released(
            released_at, was_scorer=quien in self.active_scorer_ids(), max_hole=last_hole
        )
        self._participants = [
            vuelve if p.participant_id == quien else p for p in self._participants
        ]
        self._scorer_ids = [s for s in self._scorer_ids if s != quien]
        self._hidden_by_participant_ids = [i for i in self._hidden_by_participant_ids if i != quien]
        self._stats_excluded_by_participant_ids = [
            i for i in self._stats_excluded_by_participant_ids if i != quien
        ]
        if by_creator and quien not in self._removed_by_creator_ids:
            self._removed_by_creator_ids = [*self._removed_by_creator_ids, quien]

    def remove_participant(
        self, participant_id: ParticipantId, *, by_creator: bool = False
    ) -> None:
        """
        Elimina un participante mientras la partida esta PENDING. Con `by_creator`, le
        quitó el creador y se recuerda (ADR-066); irse uno mismo no deja marca. Si ocupaba
        un hueco reservado, el hueco vuelve libre.
        """
        if not self._status.is_pending():
            raise InvalidQuickMatchStatusViolation(
                f"Cannot remove participants from a quick match in status {self._status.value}."
            )

        if participant_id == self.creator_participant_id:
            raise CreatorCannotBeRemovedViolation(
                "The creator cannot be removed; cancel the quick match instead."
            )

        if not self.is_participant(participant_id):
            raise NotQuickMatchParticipantViolation(
                f"{participant_id} is not a participant of this quick match."
            )

        now = ahora_utc_sin_zona()
        quitado = self.find_participant(participant_id)
        if quitado is not None and quitado.claimed_slot is not None:
            # Ocupaba un hueco reservado: vuelve el hueco, para él o para otro (decisión
            # del dueño, 10 dic 2026). Sin empezar no hay golpes que devolver
            self._vuelve_el_hueco(quitado, by_creator)
        else:
            self._participants = [
                p for p in self._participants if p.participant_id != participant_id
            ]
            if by_creator and participant_id not in self._removed_by_creator_ids:
                self._removed_by_creator_ids = [*self._removed_by_creator_ids, participant_id]
        self._updated_at = now

    def set_participant_handicap(
        self, participant_id: ParticipantId, handicap: float | None
    ) -> None:
        """
        Edita el handicap de un participante mientras la partida esta PENDING.

        Manual (`handicap`) para invitados, override (`custom_handicap`) para
        registrados — pensado para el resumen previo a `start()`, donde el creador
        puede ajustar el handicap de quien no tenga uno en su perfil.
        """
        if not self._status.is_pending():
            raise InvalidQuickMatchStatusViolation(
                f"Cannot edit participant handicap in status {self._status.value}."
            )

        participant = self.find_participant(participant_id)
        if participant is None:
            raise NotQuickMatchParticipantViolation(
                f"{participant_id} is not a participant of this quick match."
            )

        updated_participant = participant.with_handicap(handicap)
        now = ahora_utc_sin_zona()
        self._participants = [
            updated_participant if p.participant_id == participant_id else p
            for p in self._participants
        ]
        self._updated_at = now

    def hide_for(self, participant_id: ParticipantId) -> None:
        """
        Tira la partida a la papelera de un participante: sale de SU historial.

        Es personal y definitiva: no afecta al resto de participantes ni se
        puede deshacer. Cuando la han tirado todos los que siguen pudiendo
        (`is_trashed_by_everyone`), quien orquesta la borra de verdad.

        Solo una partida terminada o cancelada: una viva no se tira (26 nov
        2026; antes se podia en cualquier estado, y un toque de mas se llevaba
        una partida en juego). Se mira ANTES si es participante: a un extraño el
        estado le diria que la partida existe y sigue viva.

        Idempotente: tirarla dos veces no es un error.
        """
        if not self.is_participant(participant_id):
            raise NotQuickMatchParticipantViolation(
                f"{participant_id} is not a participant of this quick match."
            )

        if not self._status.is_final():
            raise InvalidQuickMatchStatusViolation(
                "A quick match can only be removed from the history once it is "
                f"completed or cancelled. Current status: {self._status.value}"
            )

        if participant_id in self._hidden_by_participant_ids:
            return

        self._hidden_by_participant_ids = [*self._hidden_by_participant_ids, participant_id]
        self._updated_at = ahora_utc_sin_zona()

    def is_trashed_by_everyone(self, active_participant_ids: Collection[ParticipantId]) -> bool:
        """
        Si ya la han tirado todos los que siguen pudiendo tirarla: es cuando se
        borra de verdad (26 nov 2026). El unico sitio de esta regla.

        Cuentan los participantes con cuenta que la conservan ACTIVA
        (`active_participant_ids`, que dice quien llama): un invitado no tiene
        historial ni papelera, y quien desactivo o perdio su cuenta ya no puede
        tirarla, asi que no la retiene. Con un solo jugador, el es «todos».

        Hace falta que alguien la haya tirado: una partida que nadie tiro no
        esta «tirada por todos» por quedarse sin jugadores activos. Y que este
        terminada o cancelada: una reabierta en juego puede estar en la papelera
        de otro, y borrar la cuenta del creador no puede llevarse de verdad una
        partida que se esta jugando (API #146, defensa en profundidad).
        """
        if not self._status.is_final() or not self._hidden_by_participant_ids:
            return False

        activos = set(active_participant_ids)
        return all(
            p.participant_id in self._hidden_by_participant_ids
            for p in self.registered_participants()
            if p.participant_id in activos
        )

    def exclude_from_stats_for(self, participant_id: ParticipantId) -> None:
        """
        Deja la partida fuera de las estadisticas de un participante, sin
        sacarla de su historial: la sigue viendo, atenuada, y puede volver
        atras cuando quiera (BE #242).

        Solo en partidas TERMINADAS. Una que aun se esta jugando todavia no
        cuenta en ninguna estadistica, asi que la marca no diria nada: seria
        una promesa sobre el futuro que ni la pantalla ni el calculo miran.

        Es personal: no afecta a los demas participantes ni borra nada.
        Idempotente.
        """
        if not self.is_participant(participant_id):
            raise NotQuickMatchParticipantViolation(
                f"{participant_id} is not a participant of this quick match."
            )

        if self._status != QuickMatchStatus.COMPLETED:
            raise InvalidQuickMatchStatusViolation(
                "Only a completed quick match can be left out of the statistics "
                f"(this one is {self._status.value})."
            )

        if participant_id in self._stats_excluded_by_participant_ids:
            return

        self._stats_excluded_by_participant_ids = [
            *self._stats_excluded_by_participant_ids,
            participant_id,
        ]
        self._updated_at = ahora_utc_sin_zona()

    def include_in_stats_for(self, participant_id: ParticipantId) -> None:
        """
        Contrario de exclude_from_stats_for. Idempotente.

        Aqui NO se exige que la partida este terminada, al reves que al
        excluir: quitar una marca es siempre seguro, y la migracion que separo
        las dos marcas pudo dejar alguna en una partida sin terminar. Exigirlo
        dejaria esa marca sin forma de quitarse.
        """
        if not self.is_participant(participant_id):
            raise NotQuickMatchParticipantViolation(
                f"{participant_id} is not a participant of this quick match."
            )

        if participant_id not in self._stats_excluded_by_participant_ids:
            return

        self._stats_excluded_by_participant_ids = [
            pid for pid in self._stats_excluded_by_participant_ids if pid != participant_id
        ]
        self._updated_at = ahora_utc_sin_zona()

    def start(self, scorer_ids: list[ParticipantId]) -> None:
        """
        Inicia la partida (PENDING -> IN_PROGRESS).

        Exige el roster completo y una configuracion de anotadores valida:
        - Entre 1 y 4 anotadores.
        - Todos deben ser participantes registrados (no invitados).
        - El creador debe estar siempre incluido.
        - No puede haber mas anotadores que participantes registrados.

        Se valida la lista que llega; después, quien ya ocupó un hueco con su enlace (y
        sigue en él) se suma como anotador de sí mismo, sin repetir y sin pasar de
        MAX_SCORERS (ADR-067): quien la empieza no tiene por qué saber que entró.
        """
        if not self._status.can_transition_to(QuickMatchStatus.IN_PROGRESS):
            raise InvalidQuickMatchStatusViolation(
                f"Cannot start a quick match in status {self._status.value}."
            )

        if not self.is_roster_complete():
            raise IncompleteRosterViolation(
                f"Quick match requires exactly {self.capacity()} participants to start "
                f"({len(self._participants)} currently)."
            )
        # Un sitio de WhatsApp preparado y sin confirmar (sin nombre ni barra, ADR-067)
        if any(p.prepared for p in self._participants):
            raise UnconfirmedSlotViolation("A WhatsApp slot has no name nor tee yet.")
        # Quien entró por el enlace en una por parejas, sin equipo todavía (ADR-066)
        if self.participants_without_team():
            raise ParticipantsWithoutTeamViolation(
                "Every participant needs a team before the match starts."
            )

        self._validate_scorer_ids(scorer_ids)

        now = ahora_utc_sin_zona()
        self._status = QuickMatchStatus.IN_PROGRESS
        # Quien ya entró con su enlace anota lo suyo, como si hubiera entrado en juego
        self._scorer_ids = self._suma_a_los_que_ocuparon(scorer_ids)
        self._started_at = now
        self._updated_at = now

    def freeze_handicaps(self, profile_handicaps: dict[UserId, float | None]) -> None:
        """
        Fija el índice con el que juega cada participante (BE #514).

        Se llama al empezar la partida, con el hándicap que tiene cada registrado
        en su perfil en ese momento. Desde entonces los golpes, los puntos y la
        vuelta propia salen de lo fijado: si no, un cambio del perfil (la
        actualización de la RFEG) recalculaba todas sus partidas ya jugadas.
        Una sola vez y solo en juego.
        """
        if self._status != QuickMatchStatus.IN_PROGRESS:
            raise InvalidQuickMatchStatusViolation(
                f"Cannot freeze handicaps in status {self._status.value}."
            )
        if any(p.handicap_frozen for p in self._participants):
            raise InvalidQuickMatchStatusViolation("Handicaps are already frozen.")

        self._participants = [
            p.frozen_with(profile_handicaps.get(p.user_id) if p.user_id else None)
            for p in self._participants
        ]
        self._updated_at = ahora_utc_sin_zona()

    def _suma_a_los_que_ocuparon(self, anotadores: list[ParticipantId]) -> list[ParticipantId]:
        """
        Los anotadores más quien ocupa un hueco con su enlace y aún no anota (se anota a sí
        mismo), sin repetir y nunca más de MAX_SCORERS. Lo comparten ocupar en juego,
        empezar y reabrir (ADR-066, ADR-067).
        """
        return [
            *anotadores,
            *(c for c in self.claimed_slot_ids() if c not in anotadores),
        ][:MAX_SCORERS]

    def _validate_scorer_ids(self, scorer_ids: list[ParticipantId]) -> None:
        if not (1 <= len(scorer_ids) <= MAX_SCORERS):
            raise InvalidScorerConfigurationViolation(
                f"scorer_ids must contain between 1 and {MAX_SCORERS} participants."
            )

        if len(set(scorer_ids)) != len(scorer_ids):
            raise InvalidScorerConfigurationViolation("scorer_ids cannot contain duplicates.")

        if self.creator_participant_id not in scorer_ids:
            raise InvalidScorerConfigurationViolation("The creator must always be a scorer.")

        registered_ids = {p.participant_id for p in self.registered_participants()}
        for sid in scorer_ids:
            if sid not in registered_ids:
                raise InvalidScorerConfigurationViolation(
                    f"{sid} is not a registered participant and cannot be a scorer."
                )

    def complete(self, now: datetime | None = None) -> None:
        """
        Finaliza la partida (IN_PROGRESS -> COMPLETED) y apunta cuándo: desde ahí
        cuentan los 7 días para reabrirla. `now`, el reloj de quien la cierra.
        """
        if not self._status.can_transition_to(QuickMatchStatus.COMPLETED):
            raise InvalidQuickMatchStatusViolation(
                f"Cannot complete a quick match in status {self._status.value}."
            )

        now = now or ahora_utc_sin_zona()
        self._status = QuickMatchStatus.COMPLETED
        self._finished_at = now
        self._updated_at = now

    def reopen(self, now: datetime) -> None:
        """
        Vuelve a poner en juego una partida terminada (API #146, ADR-065).

        Solo desde COMPLETED y dentro de su ventana; NO es una transición de la
        tabla general: con ella, `start()` volvería a empezar una terminada. Ni
        `started_at` ni `played_at` se mueven: la partida se jugó cuando se jugó.
        Quién puede reabrirla (el creador) lo decide quien llama.
        """
        if self._status != QuickMatchStatus.COMPLETED:
            raise QuickMatchNotCompletedViolation(
                f"Only a completed quick match can be reopened (this one is {self._status.value})."
            )
        if self.reopens_left == 0:
            raise ReopenLimitReachedViolation(
                f"This quick match has already been reopened {MAX_REOPENS} times."
            )
        if not self.can_be_reopened_at(now):
            # Sin fin guardado (de antes de guardarlo) no se sabe cuándo terminó
            raise ReopenWindowClosedViolation(
                "This quick match can no longer be reopened: it finished more than 7 days ago."
                if self._finished_at is not None
                else "This quick match can no longer be reopened."
            )

        self._status = QuickMatchStatus.IN_PROGRESS
        self._finished_at = None
        self._reopened_at = now
        self._reopen_count += 1
        # Quien ocupó un hueco con la partida terminada no anotaba; en juego otra vez,
        # anota él, como quien lo ocupa en juego (ADR-066)
        self._scorer_ids = self._suma_a_los_que_ocuparon(self._scorer_ids)
        self._updated_at = now

    def cancel(self) -> None:
        """
        Cancela la partida (PENDING/IN_PROGRESS -> CANCELLED). Una reabierta, no
        (decisión del dueño, 8 dic 2026): ya se jugó, y cancelarla perdería sus
        resultados; para devolverla se termina. El cierre automático tampoco la
        cancela: la vuelve a terminar (decisión 4).
        """
        if not self._status.can_transition_to(QuickMatchStatus.CANCELLED):
            raise InvalidQuickMatchStatusViolation(
                f"Cannot cancel a quick match in status {self._status.value}."
            )
        if self._is_reopened():
            raise ReopenedQuickMatchCannotBeCancelledViolation(
                "A reopened quick match cannot be cancelled: finish it to restore it."
            )

        now = ahora_utc_sin_zona()
        self._status = QuickMatchStatus.CANCELLED
        self._updated_at = now

    # ===========================================
    # METODOS ESPECIALES
    # ===========================================

    def __str__(self) -> str:
        format_value = (
            self._match_format.value
            if self._match_format
            # Uno de los dos siempre: lo exigen `_validate_format` y el CHECK
            # ck_quick_matches_exactly_one_format, pero el tipo no lo expresa
            else self._scoring_format.value  # type: ignore[union-attr]
        )
        return f"QuickMatch({format_value}, {self._status.value})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, QuickMatch) and self._id == other._id

    def __hash__(self) -> int:
        return hash(self._id)
