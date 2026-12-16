"""
QuickMatchParticipant Value Object - Participante de una partida rapida.

Admite dos variantes:
- Registrado: tiene `user_id`, sin datos manuales; opcionalmente `custom_handicap`
  como override del handicap de su perfil (`User.handicap`), fijado por el creador
  antes de confirmar la partida (p.ej. si el registrado no tiene handicap propio).
- Invitado: sin cuenta, con nombre/apellidos y `handicap` introducido a mano.

Ambas comparten `participant_id` como identificador estable (coincide con
`user_id.value` para registrados; generado para invitados), usado para
listar, eliminar y asignar anotador independientemente del tipo.
"""

from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.domain.services.cola_sin_cobertura import TramoDelHueco
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.texto_limpio import limpia_texto
from src.shared.domain.value_objects.gender import Gender

from .participant_id import ParticipantId

VALID_TEAMS = {"A", "B"}


def _nombre(first_name: str | None, last_name: str | None) -> str:
    """«Juan Pérez», o «Juan» sin apellido."""
    return " ".join(parte for parte in (first_name, last_name) if parte)


# Un nombre que solo eran etiquetas: lo que se dice, en vez de «requiere first_name»
NOMBRE_VACIO_TRAS_LIMPIAR = (
    "El nombre del invitado se queda vacío sin las etiquetas HTML: escribe un nombre."
)


MIN_HANDICAP = -10.0
MAX_HANDICAP = 54.0


@dataclass(frozen=True)
class ReleasedClaim:
    """
    Quién ocupaba el hueco cuando el creador lo liberó, y cuándo (UTC sin zona): lo que
    anotó sin cobertura antes de esa hora sigue entrando, en el hueco (2.ª pasada, ADR-066).
    """

    user_id: UserId
    released_at: datetime
    # Si se anotaba él mientras lo ocupaba: si no, lo de su cola no entra
    was_scorer: bool = False
    # Cuándo lo había ocupado y el último hoyo con golpe en la partida al liberarlo
    claimed_at: datetime | None = None
    max_hole: int | None = None

    def tramo(self) -> TramoDelHueco:
        """
        Lo suyo vale de cuando lo ocupó (incluido) a cuando se liberó (ADR-066). Sin la hora
        de ocupar (un registro de antes), nada: no se sabe desde cuándo era suyo.
        """
        return TramoDelHueco(
            hasta=self.released_at if self.claimed_at is not None else None,
            ultimo_hoyo=self.max_hole,
            desde=self.claimed_at,
            desde_incluido=True,
        )


@dataclass(frozen=True)
class ClaimedSlot:
    """
    El hueco reservado que ocupó un jugador con su cuenta (ADR-066): el id y los datos del
    invitado que era, para devolverlo tal cual si el creador lo libera.
    """

    slot_id: ParticipantId
    first_name: str
    # Un hueco basta con el nombre (decisión del dueño, 10 dic 2026)
    last_name: str | None
    handicap: float | None = None
    # Cuándo lo ocupó (UTC sin zona): lo anotado sin cobertura al hueco antes de esa hora
    # sigue entrando, a su nombre (2.ª pasada del Kind). Ausente en los de antes
    claimed_at: datetime | None = None
    # Cuándo lo liberó el creador la última vez antes de que lo ocupara esta cuenta (si lo
    # ocupó otra antes): lo anotado entonces era de la otra, no entra (ADR-066)
    released_before: datetime | None = None
    # El último hoyo con golpe en la partida al ocuparlo (ADR-066)
    max_hole: int | None = None
    # Quién anotaba el hueco al ocuparlo (el reparto de ese momento): solo lo suyo de la
    # cola entra a nombre de quien lo ocupó (ADR-066). Ausente en los de antes
    covered_by: ParticipantId | None = None
    # La barra que le puso el creador al hueco (fija: quien lo ocupa juega con ella), y con
    # la que vuelve si le libera (ADR-067). Ausente en los de antes
    tee_color: TeeColor | None = None
    tee_gender: Gender | None = None

    def tramo(self) -> TramoDelHueco:
        """Lo del anotador del hueco vale de la última liberación (excluida) a ocuparlo."""
        return TramoDelHueco(
            hasta=self.claimed_at, ultimo_hoyo=self.max_hole, desde=self.released_before
        )

    @property
    def name(self) -> str:
        """El nombre del hueco, como lo tecleó el creador («Juan» o «Juan Pérez»)."""
        return _nombre(self.first_name, self.last_name)


@dataclass(frozen=True)
class QuickMatchParticipant:
    """
    Value Object que representa a un jugador dentro de una partida rapida.

    - `team` es None para SINGLES (no hay equipos), "A" o "B" para FOURBALL/FOURSOMES.
    - Registrado: `user_id` presente, `first_name`/`last_name`/`handicap` None,
      `custom_handicap` opcional (override manual).
    - Invitado: `user_id` None, `first_name`/`last_name` obligatorios, `handicap`
      opcional, sin `custom_handicap` (usa `handicap` para lo mismo).
    - `tee_color`/`tee_gender` identifican el tee elegido para el Playing Handicap
      (par unico junto con `tee_gender` en el campo de golf, igual que `Enrollment.tee_color`
      en `competition`); opcionales, sin tee elegido no se calcula Playing Handicap.
    """

    participant_id: ParticipantId
    user_id: UserId | None
    first_name: str | None
    last_name: str | None
    handicap: float | None
    team: str | None = None
    tee_color: TeeColor | None = None
    tee_gender: Gender | None = None
    custom_handicap: float | None = None
    # El índice con el que juega, fijado al empezar la partida (BE #514). Va con
    # su propia marca porque «empezó sin hándicap» (None) es un valor fijado y
    # distinto de «partida de antes de fijarse», que sigue mirando el perfil
    starting_handicap: float | None = None
    handicap_frozen: bool = False
    # Entró con el enlace de invitación de WhatsApp (ADR-066): su id, para que el
    # creador sepa quién llegó por él
    joined_via_link_id: UUID | None = None
    # Un invitado que guarda el sitio de alguien que lo ocupará con el enlace (ADR-066)
    reserved_for_link: bool = False
    # El hueco reservado que ocupó este jugador con su cuenta (ADR-066)
    claimed_slot: ClaimedSlot | None = None
    # El hueco liberado por el creador: quién lo ocupaba y cuándo (ADR-066)
    released_claim: ReleasedClaim | None = None
    # Un sitio preparado al abrir el formulario de WhatsApp del asistente, aún sin nombre ni
    # barra (ADR-067): su enlace no vale hasta confirmarlo, y no se empieza con él
    prepared: bool = False
    # El hueco volvió a quedar libre tras ocuparlo alguien con su enlace (liberado, quitado o
    # porque se fue): el creador puede mandarle otro enlace (ADR-067). Marca propia, aparte de
    # `released_claim`, que es la de lo anotado sin cobertura y solo la deja «Liberar»
    freed_after_claim: bool = False

    def __post_init__(self) -> None:
        """Valida equipo, variante (registrado o invitado), rangos de hándicap y barra."""
        if self.team is not None and self.team not in VALID_TEAMS:
            raise ValueError(f"team debe ser 'A', 'B' o None, recibido: {self.team!r}")

        if self.user_id is not None:
            if self.first_name is not None or self.last_name is not None:
                raise ValueError("Un participante registrado no lleva first_name/last_name.")
            if self.handicap is not None:
                raise ValueError("Un participante registrado no lleva handicap manual.")
        elif not self.prepared:
            if not self.first_name or not self.first_name.strip():
                raise ValueError("Un participante invitado requiere first_name.")
            # Un hueco reservado basta con el nombre; un invitado normal, con los dos
            if not self.reserved_for_link and (not self.last_name or not self.last_name.strip()):
                raise ValueError("Un participante invitado requiere last_name.")
            if self.custom_handicap is not None:
                raise ValueError("Un invitado no lleva custom_handicap; usa handicap.")
        elif self.custom_handicap is not None:
            raise ValueError("Un invitado no lleva custom_handicap; usa handicap.")

        if self.handicap is not None and not (MIN_HANDICAP <= self.handicap <= MAX_HANDICAP):
            raise ValueError(f"handicap debe estar entre {MIN_HANDICAP} y {MAX_HANDICAP}.")
        if self.custom_handicap is not None and not (
            MIN_HANDICAP <= self.custom_handicap <= MAX_HANDICAP
        ):
            raise ValueError(f"custom_handicap debe estar entre {MIN_HANDICAP} y {MAX_HANDICAP}.")

        self._validate_starting_handicap()
        self._validate_slot_marks()
        if self.tee_gender is not None and self.tee_color is None:
            raise ValueError("tee_gender requiere tee_color (un genero solo no identifica un tee).")

    def _validate_starting_handicap(self) -> None:
        """El índice fijado (BE #514): el mismo rango que los demás, y solo si está fijado."""
        if self.starting_handicap is None:
            return
        if not self.handicap_frozen:
            raise ValueError("starting_handicap solo existe en un participante fijado.")
        if not (MIN_HANDICAP <= self.starting_handicap <= MAX_HANDICAP):
            raise ValueError(f"starting_handicap debe estar entre {MIN_HANDICAP} y {MAX_HANDICAP}.")

    def _validate_slot_marks(self) -> None:
        """Un hueco lo guarda un invitado y lo ocupa una cuenta (ADR-066)."""
        if self.reserved_for_link and self.user_id is not None:
            raise ValueError("Solo un invitado guarda un hueco para el enlace.")
        if self.claimed_slot is not None and self.user_id is None:
            raise ValueError("Solo un jugador con cuenta ocupa un hueco reservado.")
        if self.prepared and (not self.reserved_for_link or self.user_id is not None):
            raise ValueError("Solo un hueco reservado sin ocupar está preparado.")

    @property
    def is_guest(self) -> bool:
        return self.user_id is None

    @property
    def guest_name(self) -> str:
        """El nombre de un invitado o un hueco, como lo tecleó el creador."""
        return _nombre(self.first_name, self.last_name)

    @property
    def is_open_slot(self) -> bool:
        """Un hueco reservado que nadie ha ocupado todavía (ADR-066)."""
        return self.is_guest and self.reserved_for_link

    @property
    def quedo_libre_tras_ocuparse(self) -> bool:
        """
        Un hueco libre que alguien ocupó con su enlace y volvió a quedar libre (el creador le
        liberó o le quitó, o se fue él), y que nadie ha vuelto a ocupar (ADR-067): ocuparlo
        borra la marca. Uno liberado antes de la marca propia lo dice `released_claim`. Si la
        partida aún deja ocuparlo lo dice `QuickMatch.released_slot_ids`.
        """
        return self.is_open_slot and (self.freed_after_claim or self.released_claim is not None)

    def claimed_by(
        self,
        user_id: UserId,
        link_id: UUID,
        keep_handicap: bool,
        claimed_at: datetime | None = None,
        max_hole: int | None = None,
        covered_by: ParticipantId | None = None,
    ) -> "QuickMatchParticipant":
        """
        El hueco, ocupado por esa cuenta (ADR-066): mismo equipo, y el invitado apuntado
        para devolverlo. Con `keep_handicap` (ya empezada) juega con el índice del hueco: el
        fijado o, en una partida de antes de fijarlo, el del invitado. Juega con la barra del
        hueco (fija, ADR-067).
        """
        # Solo se fija al empezar: un hueco fijado es de una partida ya empezada
        fijado = self.handicap_frozen
        return replace(
            self,
            participant_id=ParticipantId(user_id.value),
            user_id=user_id,
            first_name=None,
            last_name=None,
            handicap=None,
            custom_handicap=self.handicap if keep_handicap and not fijado else None,
            starting_handicap=self.starting_handicap if fijado else None,
            handicap_frozen=fijado,
            joined_via_link_id=link_id,
            reserved_for_link=False,
            claimed_slot=ClaimedSlot(
                slot_id=self.participant_id,
                first_name=self.first_name or "",
                last_name=self.last_name,
                handicap=self.handicap,
                claimed_at=claimed_at,
                released_before=(
                    self.released_claim.released_at if self.released_claim is not None else None
                ),
                max_hole=max_hole,
                covered_by=covered_by,
                tee_color=self.tee_color,
                tee_gender=self.tee_gender,
            ),
            # Lo de quien lo ocupó antes ya no cuenta: ahora es de esta cuenta
            released_claim=None,
            freed_after_claim=False,
        )

    def released(
        self,
        released_at: datetime | None = None,
        was_scorer: bool = False,
        max_hole: int | None = None,
    ) -> "QuickMatchParticipant":
        """
        El invitado que era antes de que lo ocupara (ADR-066), con el índice fijado si lo
        había (lo anotado se jugó con él) y la barra que le puso el creador (ADR-067). Con `released_at` (lo liberó el creador), quién lo
        ocupaba, cuándo y si se anotaba (`was_scorer`), para lo que anotó sin cobertura
        antes. Si lo deja él (o le quitan), nada: lo de su cola se pierde.
        """
        hueco = self.claimed_slot
        if hueco is None:
            raise ValueError("Este participante no ocupó un hueco reservado.")
        return replace(
            self,
            participant_id=hueco.slot_id,
            user_id=None,
            # La del creador; uno ocupado antes de guardarla se queda con la de ahora
            tee_color=hueco.tee_color if hueco.tee_color is not None else self.tee_color,
            tee_gender=hueco.tee_gender if hueco.tee_color is not None else self.tee_gender,
            first_name=hueco.first_name,
            last_name=hueco.last_name,
            handicap=hueco.handicap,
            custom_handicap=None,
            joined_via_link_id=None,
            reserved_for_link=True,
            claimed_slot=None,
            # Libre otra vez tras ocuparlo, por la vía que sea: otro enlace (ADR-067)
            freed_after_claim=True,
            released_claim=(
                ReleasedClaim(
                    self.user_id,
                    released_at,
                    was_scorer,
                    claimed_at=hueco.claimed_at,
                    max_hole=max_hole,
                )
                if released_at is not None and self.user_id is not None
                else None
            ),
        )

    def effective_handicap(self, profile_handicap: float | None) -> float | None:
        """
        El Handicap Index con el que juega esta partida.

        El fijado al empezar si lo hay (BE #514): así un cambio posterior del
        perfil no mueve los golpes ni los puntos de una partida ya jugada. Si no
        —partidas empezadas antes de fijarse—, lo de siempre: el manual del
        invitado, el personalizado que puso el creador o el del perfil de hoy.
        """
        if self.handicap_frozen:
            return self.starting_handicap
        if self.is_guest:
            return self.handicap
        if self.custom_handicap is not None:
            return self.custom_handicap
        # Ocupó un hueco y su cuenta no tiene hándicap: el del hueco, de respaldo
        # (decisión del dueño, 10 dic 2026)
        if profile_handicap is None and self.claimed_slot is not None:
            return self.claimed_slot.handicap
        return profile_handicap

    def frozen_with(self, profile_handicap: float | None) -> "QuickMatchParticipant":
        """Copia con el índice de ahora fijado para el resto de la partida."""
        return replace(
            self,
            starting_handicap=self.effective_handicap(profile_handicap),
            handicap_frozen=True,
        )

    def with_team(self, team: str) -> "QuickMatchParticipant":
        """Copia en ese equipo (el creador se lo pone a quien entró sin él, ADR-066)."""
        return replace(self, team=team)

    def with_handicap(self, handicap: float | None) -> "QuickMatchParticipant":
        """
        Devuelve una copia con el handicap actualizado: `handicap` manual si es
        invitado, `custom_handicap` (override) si es registrado.
        """
        if self.is_guest:
            return replace(self, handicap=handicap)
        return replace(self, custom_handicap=handicap)

    @classmethod
    def for_user(
        cls,
        user_id: UserId,
        team: str | None = None,
        tee_color: TeeColor | None = None,
        tee_gender: Gender | None = None,
    ) -> "QuickMatchParticipant":
        """Crea un participante registrado (identificado por su UserId)."""
        return cls(
            participant_id=ParticipantId(user_id.value),
            user_id=user_id,
            first_name=None,
            last_name=None,
            handicap=None,
            team=team,
            tee_color=tee_color,
            tee_gender=tee_gender,
        )

    @classmethod
    def for_guest(
        cls,
        first_name: str,
        last_name: str | None,
        handicap: float | None = None,
        team: str | None = None,
        tee_color: TeeColor | None = None,
        tee_gender: Gender | None = None,
        reserved_for_link: bool = False,
    ) -> "QuickMatchParticipant":
        """
        Crea un participante invitado (sin cuenta), o un hueco reservado para el enlace.

        Los nombres, limpios como el de un torneo (`limpia_texto`) al entrar, aquí: no al
        leerlos de la base, donde un nombre de antes que quedara vacío rompería la partida.

        Raises:
            ValueError: Si el nombre se queda vacío sin las etiquetas («<Ana>»)
        """
        nombre = limpia_texto(first_name)
        if not nombre and first_name.strip():
            raise ValueError(NOMBRE_VACIO_TRAS_LIMPIAR)
        return cls(
            participant_id=ParticipantId.generate(),
            user_id=None,
            first_name=nombre,
            # Un apellido en blanco es no tenerlo (un hueco basta con el nombre)
            last_name=limpia_texto(last_name or "") or None,
            handicap=handicap,
            team=team,
            tee_color=tee_color,
            tee_gender=tee_gender,
            reserved_for_link=reserved_for_link,
        )

    @classmethod
    def prepared_slot(
        cls, participant_id: ParticipantId, team: str | None = None
    ) -> "QuickMatchParticipant":
        """Un sitio preparado para un invitado por WhatsApp, sin nombre ni barra (ADR-067)."""
        return cls(
            participant_id=participant_id,
            user_id=None,
            first_name=None,
            last_name=None,
            handicap=None,
            team=team,
            reserved_for_link=True,
            prepared=True,
        )

    def confirmed(
        self,
        first_name: str,
        last_name: str | None,
        tee_color: TeeColor,
        tee_gender: Gender | None,
        team: str | None,
    ) -> "QuickMatchParticipant":
        """
        El hueco con su nombre (limpio, como `for_guest`), apellidos y barra: ya no está
        preparado, y su enlace vale (ADR-067).

        Raises:
            ValueError: Si el nombre se queda vacío al limpiarlo
        """
        nombre = limpia_texto(first_name)
        if not nombre:
            raise ValueError(NOMBRE_VACIO_TRAS_LIMPIAR)
        return replace(
            self,
            first_name=nombre,
            last_name=limpia_texto(last_name or "") or None,
            tee_color=tee_color,
            tee_gender=tee_gender,
            team=team,
            prepared=False,
        )

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, QuickMatchParticipant) and self.participant_id == other.participant_id
        )

    def __hash__(self) -> int:
        return hash(self.participant_id)
