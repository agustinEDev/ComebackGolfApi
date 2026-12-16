"""DTOs para el modulo QuickMatch."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from src.modules.golf_course.application.dtos.patron_de_barra import (
    TEE_COLOR_PATTERN,
    TEE_GENDER_PATTERN,
    require_tee_pair,
)
from src.modules.quick_match.application.dto.hora_de_la_cola import HoraDeLaCola
from src.modules.quick_match.domain.entities.quick_match import MAX_NAME_LENGTH, MAX_SCORERS
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    MAX_HANDICAP,
    MIN_HANDICAP,
)


def require_guest_fields(
    last_name: str | None, tee_color: str | None, reserved_for_link: bool
) -> None:
    """
    Un invitado lleva nombre y apellidos; un hueco reservado basta con el nombre, pero
    lleva barra: con ella se calcula su hándicap de juego desde el principio (ADR-067).
    """
    if not reserved_for_link and last_name is None:
        raise ValueError("last_name is required unless the slot is reserved for the link.")
    if reserved_for_link and tee_color is None:
        raise ValueError("A slot reserved for a personal link needs its tee.")


class CreateQuickMatchRequestDTO(BaseModel):
    """DTO para crear una partida rapida. Exactamente uno de match_format/scoring_format."""

    creator_id: UUID
    golf_course_id: UUID
    match_format: str | None = Field(None, pattern="^(SINGLES|FOURBALL|FOURSOMES)$")
    scoring_format: str | None = Field(None, pattern="^(MEDAL|STABLEFORD)$")
    name: str | None = Field(
        None, max_length=MAX_NAME_LENGTH, description="Nombre opcional para diferenciar la partida"
    )
    allowance_percentage: int | None = Field(
        None, ge=50, le=100, description="Allowance WHS personalizado (50-100, incrementos de 5)."
    )
    play_mode: str = Field(
        "HANDICAP",
        pattern="^(SCRATCH|HANDICAP)$",
        description=(
            "SCRATCH juega a golpes brutos y nadie recibe golpes; HANDICAP aplica "
            "el reparto WHS. Se omite para el comportamiento habitual (HANDICAP)."
        ),
    )
    creator_tee_color: str | None = Field(None, pattern=TEE_COLOR_PATTERN)
    creator_tee_gender: str | None = Field(None, pattern=TEE_GENDER_PATTERN)
    # El id de la web (ADR-067): un reintento con el mismo devuelve la misma partida
    quick_match_id: UUID | None = None
    # La guarda el asistente sin empezar para invitar por WhatsApp (ADR-067)
    from_wizard: bool = False

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: str | None) -> str | None:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _exactly_one_format(self) -> "CreateQuickMatchRequestDTO":
        if (self.match_format is None) == (self.scoring_format is None):
            raise ValueError("Exactly one of match_format or scoring_format must be provided.")
        return self

    @model_validator(mode="after")
    def _tee_gender_requires_color(self) -> "CreateQuickMatchRequestDTO":
        require_tee_pair(self.creator_tee_color, self.creator_tee_gender)
        return self


class AddParticipantRequestDTO(BaseModel):
    """DTO para añadir un amigo registrado como participante."""

    quick_match_id: UUID
    requester_id: UUID
    friend_user_id: UUID
    team: str | None = Field(None, pattern="^(A|B)$")
    tee_color: str | None = Field(None, pattern=TEE_COLOR_PATTERN)
    tee_gender: str | None = Field(None, pattern=TEE_GENDER_PATTERN)

    @model_validator(mode="after")
    def _tee_gender_requires_color(self) -> "AddParticipantRequestDTO":
        require_tee_pair(self.tee_color, self.tee_gender)
        return self


class AddGuestParticipantRequestDTO(BaseModel):
    """DTO para añadir a mano un jugador invitado (sin cuenta) como participante."""

    quick_match_id: UUID
    requester_id: UUID
    first_name: str = Field(..., min_length=1, max_length=100)
    # Obligatorio salvo en un hueco reservado, que basta con el nombre (ADR-066)
    last_name: str | None = Field(None, min_length=1, max_length=100)
    handicap: float | None = Field(None, ge=-10.0, le=54.0)
    team: str | None = Field(None, pattern="^(A|B)$")
    tee_color: str | None = Field(None, pattern=TEE_COLOR_PATTERN)
    tee_gender: str | None = Field(None, pattern=TEE_GENDER_PATTERN)
    # Un hueco que esa persona ocupará con su cuenta y el enlace (ADR-066)
    reserved_for_link: bool = False

    @model_validator(mode="after")
    def _tee_gender_requires_color(self) -> "AddGuestParticipantRequestDTO":
        require_tee_pair(self.tee_color, self.tee_gender)
        require_guest_fields(self.last_name, self.tee_color, self.reserved_for_link)
        return self


class PrepareSlotRequestDTO(BaseModel):
    """
    El creador prepara el sitio de un invitado por WhatsApp al abrir el formulario del
    asistente (ADR-067): sin nombre ni barra, con el id que genera la web (un reintento no
    crea otro) y, en una por parejas, su equipo.
    """

    quick_match_id: UUID
    requester_id: UUID
    participant_id: UUID
    team: str | None = Field(None, pattern="^(A|B)$")


class DeletePendingQuickMatchRequestDTO(BaseModel):
    """El creador cancela el asistente: su partida sin empezar se borra (ADR-067)."""

    quick_match_id: UUID
    requester_id: UUID


class DeletePendingQuickMatchResponseDTO(BaseModel):
    """La partida borrada."""

    quick_match_id: UUID


class PrepareSlotResponseDTO(BaseModel):
    """La partida con el sitio, y si se acaba de preparar (un reintento: false)."""

    quick_match: "QuickMatchResponseDTO"
    created: bool


class ConfirmSlotRequestDTO(BaseModel):
    """Lo que el creador pone al sitio al «Añadir y enviar» (ADR-067): nombre y barra, siempre."""

    quick_match_id: UUID
    requester_id: UUID
    participant_id: UUID
    first_name: str = Field(..., min_length=1, max_length=100)
    last_name: str | None = Field(None, min_length=1, max_length=100)
    tee_color: str = Field(..., pattern=TEE_COLOR_PATTERN)
    tee_gender: str | None = Field(None, pattern=TEE_GENDER_PATTERN)
    team: str | None = Field(None, pattern="^(A|B)$")


class SetParticipantHandicapRequestDTO(BaseModel):
    """DTO para editar el handicap (manual u override) de un participante, en PENDING."""

    quick_match_id: UUID
    requester_id: UUID
    target_participant_id: UUID
    handicap: float | None = Field(None, ge=MIN_HANDICAP, le=MAX_HANDICAP)


class SetParticipantTeamRequestDTO(BaseModel):
    """El creador pone el equipo de un participante en una partida por parejas (ADR-066)."""

    quick_match_id: UUID
    requester_id: UUID
    target_participant_id: UUID
    team: str = Field(..., pattern="^(A|B)$")


class RemoveParticipantRequestDTO(BaseModel):
    """DTO para eliminar un participante (leave o kick por el creador)."""

    quick_match_id: UUID
    requester_id: UUID
    target_participant_id: UUID


class HideQuickMatchRequestDTO(BaseModel):
    """DTO para ocultar/mostrar una partida rapida del propio historial (siempre self-scoped)."""

    quick_match_id: UUID
    requester_id: UUID


class ReopenQuickMatchRequestDTO(BaseModel):
    """DTO para reabrir una partida terminada (solo el creador, API #146)."""

    quick_match_id: UUID
    requester_id: UUID


class StartQuickMatchRequestDTO(BaseModel):
    """DTO para iniciar la partida, configurando quien anota (1 a 4 anotadores)."""

    quick_match_id: UUID
    requester_id: UUID
    scorer_ids: list[UUID] = Field(..., min_length=1, max_length=MAX_SCORERS)


class QuickStartFriendDTO(BaseModel):
    """Un amigo en la partida que se crea e inicia de una vez (FE #848)."""

    kind: Literal["FRIEND"] = "FRIEND"
    friend_user_id: UUID
    team: str | None = Field(None, pattern="^(A|B)$")
    tee_color: str | None = Field(None, pattern=TEE_COLOR_PATTERN)
    tee_gender: str | None = Field(None, pattern=TEE_GENDER_PATTERN)
    handicap: float | None = Field(
        None,
        ge=MIN_HANDICAP,
        le=MAX_HANDICAP,
        description="Override del hándicap del perfil para esta partida; sin él, el del perfil.",
    )

    @model_validator(mode="after")
    def _tee_gender_requires_color(self) -> "QuickStartFriendDTO":
        require_tee_pair(self.tee_color, self.tee_gender)
        return self


class QuickStartGuestDTO(BaseModel):
    """Un invitado sin cuenta en la partida que se crea e inicia de una vez (FE #848)."""

    kind: Literal["GUEST"] = "GUEST"
    first_name: str = Field(..., min_length=1, max_length=100)
    # Obligatorio salvo en un hueco reservado, que basta con el nombre (ADR-066)
    last_name: str | None = Field(None, min_length=1, max_length=100)
    handicap: float | None = Field(None, ge=MIN_HANDICAP, le=MAX_HANDICAP)
    team: str | None = Field(None, pattern="^(A|B)$")
    tee_color: str | None = Field(None, pattern=TEE_COLOR_PATTERN)
    tee_gender: str | None = Field(None, pattern=TEE_GENDER_PATTERN)
    # Un hueco que esa persona ocupará con su cuenta y el enlace (ADR-066): se puede
    # empezar sin ella
    reserved_for_link: bool = False

    @model_validator(mode="after")
    def _tee_gender_requires_color(self) -> "QuickStartGuestDTO":
        require_tee_pair(self.tee_color, self.tee_gender)
        require_guest_fields(self.last_name, self.tee_color, self.reserved_for_link)
        return self


QuickStartPlayerDTO = Annotated[
    QuickStartFriendDTO | QuickStartGuestDTO, Field(discriminator="kind")
]


def require_unique(ids: list[UUID], field: str) -> list[UUID]:
    """Sin repetidos: lo comparten el DTO y el body de la ruta."""
    if len(set(ids)) != len(ids):
        raise ValueError(f"{field} must not contain duplicates.")
    return ids


class CreateAndStartQuickMatchRequestDTO(CreateQuickMatchRequestDTO):
    """
    Crear e iniciar una partida rápida en una sola petición (FE #848).

    Lo del alta, más los jugadores EN EL ORDEN en que se añadieron, los cambios
    de hándicap y quién anota: el asistente no crea nada hasta «Confirmar e
    iniciar», y salir a medias no deja una partida pendiente.

    - `quick_match_id` lo genera el cliente: reintentar tras perder la
      respuesta devuelve la misma partida en vez de crear otra.
    - Los anotadores van por su UserId, que es el `participant_id` de un
      registrado; un invitado no puede anotar.
    """

    quick_match_id: UUID
    creator_handicap: float | None = Field(None, ge=MIN_HANDICAP, le=MAX_HANDICAP)
    participants: list[QuickStartPlayerDTO] = Field(default_factory=list, max_length=3)
    scorer_user_ids: list[UUID] = Field(..., min_length=1, max_length=MAX_SCORERS)

    @field_validator("scorer_user_ids")
    @classmethod
    def _unique_scorer_user_ids(cls, value: list[UUID]) -> list[UUID]:
        return require_unique(value, "scorer_user_ids")


class CreateAndStartQuickMatchResponseDTO(BaseModel):
    """La partida, y si se acaba de crear o ya existía (reintento con el mismo id)."""

    quick_match: "QuickMatchResponseDTO"
    created: bool


class CreateQuickMatchResponseDTO(BaseModel):
    """La partida creada, y si se acaba de crear o ya existía (el id de la web, ADR-067)."""

    quick_match: "QuickMatchResponseDTO"
    created: bool


class SubmitHoleScoreRequestDTO(BaseModel):
    """
    DTO para registrar/actualizar el score propio de un hoyo (solo anotadores).

    `score` nulo es la raya: el hoyo queda anotado como recogido. El campo sigue
    siendo obligatorio en el body —`Field(...)`—, asi que omitirlo no es lo
    mismo que mandarlo nulo y no se puede borrar un score por descuido.
    """

    quick_match_id: UUID
    player_user_id: UUID
    hole_number: int = Field(..., ge=1, le=18)
    score: int | None = Field(..., ge=1, le=15)
    # Cuándo se anotó en el móvil (la cola sin cobertura): con ella, lo que anotó quien ocupaba
    # un hueco antes de que el creador lo liberara entra en el hueco (ADR-066)
    annotated_at: HoraDeLaCola | None = None


class SubmitProxyHoleScoreRequestDTO(BaseModel):
    """DTO para que un anotador registre el score de otro participante asignado."""

    quick_match_id: UUID
    scorer_user_id: UUID
    target_participant_id: UUID
    hole_number: int = Field(..., ge=1, le=18)
    score: int | None = Field(..., ge=1, le=15)
    # Cuándo se anotó en el móvil (la hora de la cola sin cobertura): con ella, lo anotado a
    # un hueco antes de que lo ocuparan entra a nombre de quien lo ocupó (ADR-066)
    annotated_at: HoraDeLaCola | None = None


class QuickMatchParticipantDTO(BaseModel):
    """DTO de un participante enriquecido con su nombre."""

    participant_id: UUID
    user_id: UUID | None = None
    name: str
    # Para rellenar el asistente al repetir la partida sin partir `name` a ojo
    # (BE #717, FE #1021)
    first_name: str | None = Field(
        default=None,
        description="Nombre del invitado, como se creo. Nulo en los registrados.",
    )
    last_name: str | None = Field(
        default=None,
        description="Apellidos del invitado, como se creo. Nulo en los registrados.",
    )
    handicap: float | None = None
    team: str | None = None
    is_guest: bool = False
    tee_color: str | None = None
    tee_gender: str | None = None
    joined_via_link: bool = Field(
        default=False,
        description=(
            "True si entró con el enlace de invitación de WhatsApp (ADR-066). Solo lo ve "
            "el creador; para los demás, siempre false."
        ),
    )
    team_pending: bool = Field(
        default=False,
        description=(
            "True si la partida es por parejas y aún no tiene equipo: entró con el enlace y "
            "el creador se lo pone (PUT .../participants/{id}/team). Sin él no se empieza."
        ),
    )
    reserved_for_link: bool = Field(
        default=False,
        description=(
            "True si es un hueco reservado (ADR-066) que nadie ha ocupado: un invitado que "
            "ocupa con su enlace personal (`POST /invite-links/{token}/join`, ADR-067)."
        ),
    )
    prepared: bool = Field(
        default=False,
        description=(
            "True si es un sitio de WhatsApp preparado y sin confirmar (ADR-067): aún sin "
            "nombre ni barra; su enlace no vale y no se empieza con él."
        ),
    )
    claimed: bool = Field(
        default=False,
        description=(
            "True si ocupó con su cuenta un hueco reservado: el creador puede liberarlo "
            "(`POST .../participants/{id}/release`)."
        ),
    )
    slot_name: str | None = Field(
        default=None,
        description="El nombre del hueco que ocupó («Juan Pérez»); null si no ocupó ninguno.",
    )
    slot_id: UUID | None = Field(
        default=None,
        description=(
            "Solo para el creador: el id del hueco que ocupó con su enlace (el `participant_id` "
            "que vuelve a tener al liberarlo), para pedir su enlace personal (`personal_for`) "
            "tras «Liberar». Null para los demás y en quien no ocupó ninguno (ADR-067)."
        ),
    )
    released: bool = Field(
        default=False,
        description=(
            "Solo para el creador: el hueco libre lo liberó él tras ocuparlo alguien "
            "(«Liberar») y aún se puede ocupar (la ventana de ocupar: sin empezar, en juego o "
            "terminada hace 48 h como mucho), para ofrecerle «Enviar otro enlace» también al "
            "volver; su enlace se pide con el `participant_id` del hueco. False para los demás, "
            "en cualquier otra fila y en la vista compartida (ADR-067)."
        ),
    )


class QuickMatchResponseDTO(BaseModel):
    """DTO de respuesta completa de una partida rapida."""

    id: UUID
    creator_id: UUID
    golf_course_id: UUID
    match_format: str | None = None
    scoring_format: str | None = None
    status: str
    name: str | None = None
    allowance_percentage: int | None = None
    effective_allowance: int
    play_mode: str = "HANDICAP"
    participants: list[QuickMatchParticipantDTO]
    scorer_ids: list[UUID]
    excluded_from_stats: bool = Field(
        default=False,
        description=(
            "True si QUIEN PREGUNTA ha dejado esta partida fuera de sus estadisticas. "
            "La partida se sigue viendo en su historial, marcada. Es por usuario: "
            "la misma partida puede contar para un participante y no para otro."
        ),
    )
    created_at: datetime
    updated_at: datetime
    played_at: datetime | None = Field(
        default=None,
        description=(
            "Cuando se jugo, en UTC con su zona: al empezar, o al crearla si nunca "
            "empezo. Es la fecha que se enseña (H5)."
        ),
    )
    finished_at: datetime | None = Field(
        default=None,
        description=(
            "Cuando se termino la ultima vez, en UTC con su zona. Null si no esta "
            "terminada, o si se termino antes de guardarlo (API #146)."
        ),
    )
    reopen_until: datetime | None = Field(
        default=None,
        description=(
            "Hasta cuando se puede reabrir (7 dias desde el ultimo fin), en UTC con su "
            "zona. Null si no hay ventana."
        ),
    )
    slots_claimable_until: datetime | None = Field(
        default=None,
        description=(
            "Hasta cuando se ocupa o se libera un hueco reservado de la terminada (48 h "
            "desde el ultimo fin; ya no sigue a `reopen_until`), en UTC con su zona. Null "
            "sin terminar (se puede siempre), sin fin guardado, o sin huecos libres ni "
            "ocupados (ADR-066)."
        ),
    )
    can_reopen: bool = Field(
        default=False,
        description=(
            "True si QUIEN PREGUNTA puede reabrirla ahora: es el creador, esta terminada, "
            "dentro de su ventana y no la ha tirado a su papelera."
        ),
    )
    reopens_left: int = Field(
        default=0,
        description="Cuantas veces mas se puede reabrir, de 3 en total (API #146).",
    )
    reopened_at: datetime | None = Field(
        default=None,
        description=(
            "Cuando se reabrio la ultima vez, en UTC con su zona; null si nunca. Una en "
            "juego con este campo es una reabierta (API #146)."
        ),
    )
    can_cancel: bool = Field(
        default=False,
        description=(
            "True si QUIEN PREGUNTA puede cancelarla: es el creador y esta pendiente o en "
            "juego sin haberse reabierto (una reabierta se termina, no se cancela)."
        ),
    )


class HideQuickMatchResponseDTO(QuickMatchResponseDTO):
    """
    La respuesta de tirar una partida a la papelera (26 nov 2026): la partida,
    como siempre, y si con eso se ha borrado de verdad. En un DTO aparte para
    que `deleted` no viaje en el detalle ni en la lista, donde no dice nada.
    """

    deleted: bool = Field(
        default=False,
        description=(
            "True cuando con esta papelera la han tirado ya todos sus jugadores y la "
            "partida se ha BORRADO de verdad: lo que viene es su ultima foto, y desde "
            "ahora responde 404."
        ),
    )


class PaginatedQuickMatchResponseDTO(BaseModel):
    """DTO paginado de partidas rapidas."""

    quick_matches: list[QuickMatchResponseDTO]
    total_count: int
    page: int
    limit: int


class HoleScoreResponseDTO(BaseModel):
    """DTO de un score de hoyo registrado. `score` nulo es la raya."""

    hole_number: int
    participant_id: UUID
    score: int | None
    recorded_by_participant_id: UUID


class QuickMatchStandingResponseDTO(BaseModel):
    """DTO del estado del partido calculado a partir de los scores registrados."""

    status: str
    leading_team: str | None = None
    holes_played: int
    holes_remaining: int
    is_decided: bool


class ScoringAssignmentDTO(BaseModel):
    """DTO del reparto de anotacion: que participantes cubre cada anotador."""

    scorer_participant_id: UUID
    scorer_name: str
    covered_participant_ids: list[UUID]


class ParticipantStrokesDTO(BaseModel):
    """
    Golpes que recibe un participante, ya resueltos por el backend.

    Se expone para que la tarjeta pinte exactamente los mismos golpes que se han
    usado para decidir cada hoyo. El frontend conserva su propio calculo para
    poder anotar sin conexion, pero mientras haya red este es el dato bueno.
    """

    participant_id: UUID
    playing_handicap: int
    # Numero de hoyo -> golpes en ese hoyo, CON SIGNO (negativo si los cede, que
    # es lo que hace un handicap plus). Solo los hoyos con golpe.
    strokes_by_hole: dict[int, int] = Field(default_factory=dict)


class QuickMatchDetailResponseDTO(QuickMatchResponseDTO):
    """DTO de detalle: partida + scores + standing + reparto de anotacion."""

    hole_scores: list[HoleScoreResponseDTO]
    standing: QuickMatchStandingResponseDTO | None = None
    scoring_assignments: list[ScoringAssignmentDTO] = Field(default_factory=list)
    participant_strokes: list[ParticipantStrokesDTO] = Field(default_factory=list)


class SharedQuickMatchParticipantDTO(BaseModel):
    """
    Un participante en la vista de solo lectura (bloque K).

    `name` nulo: quien mira no puede ver su nombre. Con `is_guest`, el cliente
    pinta «un invitado»; sin el, «un jugador» (bloqueo o cuenta desactivada),
    igual que en Actividad.
    """

    participant_id: UUID
    user_id: UUID | None = None
    name: str | None = None
    first_name: str | None = Field(
        default=None,
        description="Nombre del invitado. Nulo en los registrados y, como `name`, si quien mira no puede verlo.",
    )
    last_name: str | None = Field(
        default=None,
        description="Apellidos del invitado. Nulo en los registrados y, como `name`, si quien mira no puede verlo.",
    )
    handicap: float | None = None
    team: str | None = None
    is_guest: bool = False
    tee_color: str | None = None
    tee_gender: str | None = None
    joined_via_link: bool = Field(
        default=False,
        description="Como en el detalle: si entró con el enlace de invitación, solo para su creador.",
    )
    team_pending: bool = Field(
        default=False, description="Como en el detalle: sin equipo todavía en una por parejas."
    )
    reserved_for_link: bool = Field(
        default=False, description="Como en el detalle: un hueco reservado sin ocupar."
    )
    prepared: bool = Field(
        default=False, description="Como en el detalle: un sitio de WhatsApp sin confirmar."
    )
    claimed: bool = Field(default=False, description="Como en el detalle: ocupó un hueco.")
    slot_name: str | None = Field(default=None, description="Como en el detalle.")
    slot_id: UUID | None = Field(
        default=None, description="Como en el detalle: solo para el creador."
    )
    released: bool = Field(
        default=False, description="Siempre false: solo lectura, ni el creador manda enlaces."
    )


class SharedScoringAssignmentDTO(BaseModel):
    """El reparto de anotacion en solo lectura: `scorer_name` nulo, como `name`."""

    scorer_participant_id: UUID
    scorer_name: str | None = None
    covered_participant_ids: list[UUID]


class SharedQuickMatchDetailResponseDTO(BaseModel):
    """
    La partida rapida de un amigo, en solo lectura (bloque K, 22 oct 2026).

    Lleva los mismos campos que `QuickMatchDetailResponseDTO` —la pantalla de
    la partida la pinta sin cambios— salvo que los nombres pueden venir nulos.
    Es un contrato aparte, y no el detalle con los nombres opcionales, para no
    tocar el de quien anota: ahi el nombre sigue siendo obligatorio.
    """

    id: UUID
    creator_id: UUID
    golf_course_id: UUID
    match_format: str | None = None
    scoring_format: str | None = None
    status: str
    name: str | None = None
    allowance_percentage: int | None = None
    effective_allowance: int
    play_mode: str = "HANDICAP"
    participants: list[SharedQuickMatchParticipantDTO]
    scorer_ids: list[UUID]
    excluded_from_stats: bool = False
    created_at: datetime
    updated_at: datetime
    played_at: datetime | None = None
    # Los de reabrir (API #146), como en el detalle
    finished_at: datetime | None = None
    reopen_until: datetime | None = None
    # El de ocupar un hueco, aparte (48 h; ADR-066)
    slots_claimable_until: datetime | None = None
    can_reopen: bool = False
    reopens_left: int = 0
    reopened_at: datetime | None = None
    can_cancel: bool = False
    hole_scores: list[HoleScoreResponseDTO]
    standing: QuickMatchStandingResponseDTO | None = None
    scoring_assignments: list[SharedScoringAssignmentDTO] = Field(default_factory=list)
    participant_strokes: list[ParticipantStrokesDTO] = Field(default_factory=list)
    read_only: bool = Field(
        default=True,
        description="Siempre True: esta vista no deja anotar ni tocar nada.",
    )
    viewer_is_participant: bool = Field(
        default=False,
        description="Si quien mira jugo la partida: entonces ve todos los nombres.",
    )


CreateAndStartQuickMatchResponseDTO.model_rebuild()
CreateQuickMatchResponseDTO.model_rebuild()
PrepareSlotResponseDTO.model_rebuild()


class ClaimReservedSlotRequestDTO(BaseModel):
    """
    Quién ocupa qué hueco reservado y con qué enlace, ya comprobado (ADR-066); juega con la
    barra del hueco, la que le puso el creador (fija, ADR-067).
    """

    quick_match_id: UUID
    user_id: UUID
    invite_link_id: UUID
    participant_id: UUID


class ClaimReservedSlotResponseDTO(BaseModel):
    """
    Si ya lo había ocupado, el nombre del hueco, y si estaba terminada (lo suyo se publica
    después de guardar).
    """

    already_in: bool
    slot_name: str | None = None
    finished: bool = False


class PublishClaimedSlotRequestDTO(BaseModel):
    """La partida terminada y quien acaba de ocupar su hueco, ya confirmado (ADR-066)."""

    quick_match_id: UUID
    user_id: UUID


class ReleaseReservedSlotRequestDTO(BaseModel):
    """El creador libera el hueco que ocupó un jugador (ADR-066)."""

    quick_match_id: UUID
    requester_id: UUID
    target_participant_id: UUID


class ReservedSlotDTO(BaseModel):
    """Un hueco reservado sin ocupar, con la barra que le puso el creador (ADR-067)."""

    participant_id: UUID
    tee_color: str | None = None
    tee_gender: str | None = None
    # Un sitio de WhatsApp aún sin nombre ni barra: tiene enlace, pero no vale todavía
    prepared: bool = False


class GetQuickMatchInviteCardRequestDTO(BaseModel):
    """De qué partida se pide lo que enseña su enlace."""

    quick_match_id: UUID


class QuickMatchInviteCardDTO(BaseModel):
    """Lo que el enlace enseña de una partida rápida (ADR-066)."""

    creator_id: UUID
    name: str | None = None
    played_at: datetime = Field(
        ..., description="Cuándo se juega (al empezar, o al crearla), en UTC sin zona."
    )
    golf_course_id: UUID
    format: str = Field(..., description="SINGLES, FOURBALL, FOURSOMES o el del partido libre.")
    player_ids: list[UUID] = Field(
        default_factory=list, description="Los jugadores con cuenta ya dentro (con el creador)."
    )
    reserved_slots: list[ReservedSlotDTO] = Field(
        default_factory=list,
        description="Los huecos reservados sin ocupar, mientras se pueden ocupar.",
    )
