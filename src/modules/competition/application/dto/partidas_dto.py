"""DTOs de las partidas de las franjas de stroke play (#251, PR 4)."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from src.modules.competition.application.dto.scoring_dto import SubmitHoleScoreBodyDTO
from src.modules.competition.domain.value_objects.orden_de_salida import OrdenDeSalida


class GenerateTeeGroupsRequestDTO(BaseModel):
    """Generar las partidas de una franja."""

    order: OrdenDeSalida = Field(
        ..., description="HIGH_FIRST: los hándicaps más altos salen primero; LOW_FIRST, al revés."
    )


class MoveTeeGroupPlayerRequestDTO(BaseModel):
    """Mover a un jugador a otra partida, intercambiando o a una nueva al final."""

    user_id: UUID = Field(..., description="Quién se mueve.")
    group_id: UUID | None = Field(
        None, description="La partida de destino; null para una nueva al final."
    )
    swap_with_user_id: UUID | None = Field(
        None, description="Con quién de la de destino se intercambia, si está llena."
    )


class ReorderTeeGroupsRequestDTO(BaseModel):
    """El orden de salida: todas las partidas de la franja, una vez."""

    # Tantas como salidas puede tener una hoja (6:00-20:00 cada 5 min son 169)
    group_ids: list[UUID] = Field(..., max_length=200)


class TeeGroupMarkerDTO(BaseModel):
    """Quién marca a quién."""

    user_id: UUID
    marks_user_id: UUID


class TeeGroupMarkersRequestDTO(BaseModel):
    """Los marcadores de una partida: todos los jugadores, nadie a sí mismo."""

    markers: list[TeeGroupMarkerDTO] = Field(..., max_length=4)


class TeeGroupPlayerDTO(BaseModel):
    """Un jugador de una partida, con la foto que se sacó al generarla."""

    user_id: UUID
    name: str
    handicap: Decimal = Field(..., description="El hándicap fijado al cerrar las inscripciones.")
    playing_handicap: int = Field(..., description="Con signo: un plus es negativo.")
    tee_color: str
    tee_gender: str | None
    strokes_by_hole: list[int] = Field(
        ..., description="Los 18 hoyos en orden, con signo: lo que recibe (o da) en cada uno."
    )
    marks_user_id: UUID | None = Field(None, description="A quién marca; null en una partida de 1.")
    brought_in: bool = Field(
        False, description="Vino de otra partida a acompañar al que se quedó solo."
    )
    card_status: str = Field(
        "JUGANDO",
        description=(
            "JUGANDO, ENTREGADA, RETIRADO o NO_PRESENTADO. Un no presentado sigue en su "
            "partida pero no ocupa sitio ni se mueve."
        ),
    )


class TeeGroupDTO(BaseModel):
    """Una partida de la franja."""

    id: UUID
    number: int
    tee_time: str = Field(..., description="HH:MM, hora del campo.")
    status: str
    incomplete: bool = Field(..., description="De un solo jugador, por bajas: sin marcador.")
    can_change: bool | None = Field(
        None,
        description=(
            "Solo en la vista de la franja: si aún se puede mover, reordenar o cambiar sus "
            "marcadores, porque no ha salido (ni le llegó su hora ni tiene golpes), también "
            "con la franja empezada (#544). `editable` de la franja sigue diciendo si se "
            "pueden generar o borrar."
        ),
    )
    players: list[TeeGroupPlayerDTO]


class UnassignedPlayerDTO(BaseModel):
    """Alguien con plaza en la franja y sin partida: para colocarlo."""

    user_id: UUID
    name: str


class TeeGroupsResponseDTO(BaseModel):
    """Las partidas de una franja."""

    round_id: UUID
    editable: bool = Field(
        ...,
        description=(
            "Si quien pregunta puede generarlas o cambiarlas ahora: solo el organizador "
            "o un admin, hasta la 1.ª salida (#541)."
        ),
    )
    can_add_group: bool = Field(
        False,
        description=(
            "Si cabe una partida nueva: hasta la 1.ª salida, si quedan salidas; con la "
            "franja empezada, si queda alguna libre cuya hora aún no ha llegado (#544)."
        ),
    )
    unassigned_players: list[UnassignedPlayerDTO] = Field(
        ..., description="Con plaza en la franja y sin partida, por orden de llegada."
    )
    groups: list[TeeGroupDTO]


class MyTeeGroupDTO(BaseModel):
    """Una partida mía: en qué franja y día, y la partida con mis compañeros."""

    round_id: UUID
    round_date: date
    session_type: str
    golf_course_id: UUID = Field(..., description="Campo de la franja")
    golf_course_name: str | None = Field(
        default=None, description="Su nombre, para «Mis Próximos Partidos»; null si no está"
    )
    group: TeeGroupDTO


class MyTeeGroupsResponseDTO(BaseModel):
    """Mis partidas en una competición, por día y hora de salida."""

    groups: list[MyTeeGroupDTO]


class TeeGroupHoleDTO(BaseModel):
    """Un hoyo de un jugador: su lado, el de su marcador y si coinciden."""

    hole: int
    par: int
    meters: int | None = Field(
        None,
        description=(
            "Metros del hoyo desde la barra del jugador, para el mapa del hoyo; "
            "null si la barra no los trae o el campo no está."
        ),
    )
    stroke_index: int | None = Field(
        None,
        ge=1,
        le=18,
        description=(
            "Hándicap del hoyo (1-18) desde la barra del jugador, para la tarjeta; "
            "null si el campo o su tarjeta no están. Informativo: los golpes que recibe "
            "(`strokes_received`) son los fijados al cerrar las inscripciones."
        ),
    )
    strokes_received: int = Field(..., description="Con signo: un plus los da.")
    own_score: int | None
    own_submitted: bool
    marker_score: int | None
    marker_submitted: bool
    marker_by: UUID | None = Field(
        None,
        description=(
            "Quién puso el lado del marcador: tras cambiar el círculo, puede no ser "
            "quien marca ahora."
        ),
    )
    marker_by_name: str | None = Field(
        None, description="Su nombre, aunque ya no esté en la partida (o sea el organizador)."
    )
    status: str = Field(..., description="PENDING, MATCH o MISMATCH.")


class TeeGroupTotalsDTO(BaseModel):
    """Lo validado de una tarjeta."""

    thru: int = Field(..., description="Hoyos validados, en cualquier orden (P15).")
    points: int
    gross_points: int
    gross: int
    net: int
    to_par_net: int
    to_par_gross: int
    complete: bool


class TeeGroupScoringPlayerDTO(BaseModel):
    user_id: UUID
    name: str
    playing_handicap: int
    tee_color: str
    tee_gender: str | None = Field(
        None, description="El de sus barras (MALE o FEMALE): para «Retirada», «No presentada»."
    )
    card_status: str = Field(..., description="JUGANDO, ENTREGADA, RETIRADO o NO_PRESENTADO.")
    marks_user_id: UUID | None
    marked_by_user_id: UUID | None = Field(
        ..., description="Quién le marca; null si nadie: valida el organizador."
    )
    brought_in: bool = Field(
        False, description="Vino de otra partida a acompañar al que se quedó solo."
    )
    played: bool = Field(
        False,
        description=(
            "Si jugó: anotó algo desde su pantalla o tiene algo en su tarjeta. Entonces no "
            "se le puede marcar no presentado (409 PLAYER_HAS_STROKES): se le retira."
        ),
    )
    holes: list[TeeGroupHoleDTO]
    totals: TeeGroupTotalsDTO


class TeeGroupScoringViewDTO(BaseModel):
    """La partida para anotar (pestaña 1) y ver las tarjetas de los suyos (pestaña 3)."""

    group_id: UUID
    round_id: UUID
    golf_course_id: UUID = Field(..., description="Campo de la franja: para pedir su mapa de hoyos")
    golf_course_name: str | None = Field(
        default=None, description="Su nombre, bajo el título de la anotación; null si no está"
    )
    golf_course_country_code: str | None = Field(
        default=None,
        description="País del campo (ISO 3166-1 alfa-2): el mapa solo tiene imagen en España; null si no está",
    )
    number: int
    tee_time: str
    status: str
    scoring_opens_at: datetime | None = Field(
        ..., description="La primera salida de la franja (P1); null sin zona horaria."
    )
    tournament_type: str
    picked_up_allowed: bool = Field(..., description="Stableford sí; Medal no.")
    i_mark_user_id: UUID | None = Field(..., description="A quién marca quien mira.")
    players: list[TeeGroupScoringPlayerDTO]


class SubmitTeeGroupScoreBodyDTO(SubmitHoleScoreBodyDTO):
    """
    El body de la Ryder, para una partida: con algún golpe.

    Sin ninguno arrancaría la partida y la competición sin escribir nada. La
    Ryder no se toca: allí sigue aceptándose. `acting_as` (el admin anotando
    por otro) aquí no existe: para eso está la corrección del organizador.
    """

    @model_validator(mode="after")
    def _algun_golpe(self) -> "SubmitTeeGroupScoreBodyDTO":
        if not self.model_fields_set & {"own_score", "marked_score"}:
            raise ValueError("Falta own_score o marked_score")
        if "acting_as" in self.model_fields_set:
            raise ValueError("acting_as no existe en las partidas: corrige como organizador")
        return self


class CorrectHoleBodyDTO(BaseModel):
    """
    El organizador mete el lado del jugador, el del marcador o los dos (P4, P9, P11).

    Como al anotar, omitir un campo no lo toca y nulo es levantar bola (no en Medal).
    """

    own_score: int | None = Field(None, ge=1, le=15, description="El lado del jugador.")
    marker_score: int | None = Field(None, ge=1, le=15, description="El lado del marcador.")

    @model_validator(mode="after")
    def _algun_lado(self) -> "CorrectHoleBodyDTO":
        # Vacía arrancaría la partida sin un golpe y dejaría una fila que no
        # cuenta como jugada pero impide borrar la franja
        if not self.model_fields_set:
            raise ValueError("Falta own_score o marker_score")
        return self


class StandingCardDTO(BaseModel):
    """Una tarjeta que se abre desde la clasificación: su partida y su jornada."""

    group_id: UUID
    round_id: UUID
    round_date: date
    session_type: str = Field(..., description="MORNING, AFTERNOON o EVENING.")


class StandingRowDTO(BaseModel):
    """Una fila de una clasificación de stroke play."""

    position: int | None = Field(..., description="null sin puesto: sin empezar, NR o NP.")
    tied: bool = Field(..., description="Comparte puesto («T3»): no hay desempate automático.")
    user_id: UUID | None = Field(
        ..., description="null para un visitante sin sesión (release social 3)."
    )
    name: str
    category: int | None
    handicap: Decimal
    value: int | None = Field(
        ...,
        description="Stableford: puntos (brutos en el scratch). Medal: golpes respecto al par.",
    )
    cards: int
    thru: int
    retired: bool = Field(
        False,
        description=(
            "Su última tarjeta jugada (ni de no presentado ni sin empezar) quedó retirada. "
            "En Stableford sigue CLASIFICADO con lo jugado; en Medal su status ya es NR."
        ),
    )
    status: str = Field(..., description="CLASIFICADO, SIN_EMPEZAR, NR o NP.")
    gross_strokes: int | None = Field(
        None, description="Golpes brutos de lo que cuenta (suma o mejor tarjeta); null sin puesto."
    )
    net_strokes: int | None = Field(
        None, description="Golpes netos de lo que cuenta (suma o mejor tarjeta); null sin puesto."
    )
    tee_gender: str | None = Field(
        None,
        description=(
            "El de sus barras (MALE o FEMALE): para «No presentada», «Retirada». null para "
            "un visitante sin sesión."
        ),
    )
    played_cards: list[StandingCardDTO] = Field(
        default_factory=list,
        description=(
            "Sus tarjetas con algo anotado que quien mira puede abrir, por calendario: "
            "para ir de su fila a su tarjeta. Vacía sin sesión, sin nada anotado o si "
            "no le toca verla."
        ),
    )


class StandingsResponseDTO(BaseModel):
    """Una clasificación: la de una franja, la general o la scratch."""

    tournament_type: str
    scale: str = Field(..., description="NETA o SCRATCH.")
    rule: str = Field(..., description="ACCUMULATED o BEST_CARD.")
    category: int | None
    rows: list[StandingRowDTO]
    me: StandingRowDTO | None = Field(
        None, description="Scratch: la fila de quien mira si queda fuera del corte."
    )
