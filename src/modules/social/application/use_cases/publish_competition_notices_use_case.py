"""Caso de Uso: Los avisos de Actividad que salen de una competicion (BE-2)."""

from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Iterable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any
from uuid import UUID

from src.modules.social.application.avisos_de_actividad import avisa_lo_retirado, publica_y_avisa
from src.modules.social.application.exclusive_achievements import lock_players
from src.modules.social.application.publication import stamp_for_publication
from src.modules.social.domain.entities.activity_event import ActivityEvent
from src.modules.social.domain.repositories.activity_event_repository_interface import (
    ActivityEventRepositoryInterface,
)
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

# Como los logros de torneo: a mediodia UTC el dia cae en el mismo sitio en
# cualquier zona de -12 a +12
_MEDIODIA_UTC = time(12, 0)

# Los avisos que salen de una competicion: todos menos los logros y la
# partida rapida
_AVISOS_DE_TORNEO = frozenset(
    {
        ActivityEventType.ENROLLMENT_APPROVED,
        ActivityEventType.INVITED_TO_TOURNAMENT,
        ActivityEventType.ENROLLMENT_REQUEST_CLOSED,
        ActivityEventType.ENROLLMENT_REJECTED,
        ActivityEventType.ENROLLMENT_REMOVED,
        ActivityEventType.ENROLLED_IN_TOURNAMENT,
        ActivityEventType.TOURNAMENT_MATCH_RESULT,
        ActivityEventType.TOURNAMENT_FINAL_STANDING,
        ActivityEventType.ENROLLMENT_CONFIRMED,
        ActivityEventType.TEE_TIME_ASSIGNED,
        ActivityEventType.PLAYER_JOINED,
        ActivityEventType.PLACE_FROM_WAITING_LIST,
        ActivityEventType.ENROLLMENT_NO_PLACE,
        ActivityEventType.TEE_WINDOW_REMOVED,
        ActivityEventType.HANDICAPS_NOT_UPDATED,
        ActivityEventType.RFEG_HANDICAP_NOT_FOUND,
        ActivityEventType.ENROLLMENTS_CLOSED,
        ActivityEventType.ENROLLMENT_CLOSE_BLOCKED,
        ActivityEventType.INVITATION_ACCEPTABLE_AGAIN,
        ActivityEventType.TEAMS_UNDONE_BY_ENTRY,
    }
)

# Los que salen de una inscripcion (su id es el origen): se renuevan. Desde
# que una inscripcion cerrada se reutiliza al volver a entrar (release social
# 2), el mismo id puede recibir dos veces el mismo aviso, y con la clave unica
# el segundo se saltaba y quedaba el viejo con su fecha de antes
_SE_RENUEVAN = frozenset(
    {
        ActivityEventType.ENROLLMENT_APPROVED,
        ActivityEventType.ENROLLMENT_REQUEST_CLOSED,
        ActivityEventType.ENROLLMENT_REJECTED,
        ActivityEventType.ENROLLMENT_REMOVED,
        # Otra vez a la espera, o con plaza: el de antes se va (28 oct 2026)
        ActivityEventType.PLAYER_JOINED,
        ActivityEventType.PLACE_FROM_WAITING_LIST,
        ActivityEventType.ENROLLMENT_NO_PLACE,
        ActivityEventType.TEE_WINDOW_REMOVED,
        # Uno por torneo: otra pasada u otra actualización lo pone al día
        ActivityEventType.HANDICAPS_NOT_UPDATED,
        ActivityEventType.RFEG_HANDICAP_NOT_FOUND,
        # Del cierre por el plazo (15 nov 2026), uno por competicion: se puede
        # cerrar otra vez (reabierta y movida) o bloquear con otro plazo
        ActivityEventType.ENROLLMENTS_CLOSED,
        ActivityEventType.ENROLLMENT_CLOSE_BLOCKED,
        # Se puede reabrir otra vez, o volver a deshacer los equipos (15 nov 2026)
        ActivityEventType.INVITATION_ACCEPTABLE_AGAIN,
        ActivityEventType.TEAMS_UNDONE_BY_ENTRY,
    }
)

# Los de una invitacion pendiente (su id es el origen): se van al responderla, al
# retirarla o al cerrarse sola; «ya puedes aceptar» es una invitacion que vuelve a
# estar pendiente (P2, 15 nov 2026)
_DE_INVITACION = (
    ActivityEventType.INVITED_TO_TOURNAMENT,
    ActivityEventType.INVITATION_ACCEPTABLE_AGAIN,
)

# Lo que deja de ser cierto al entrar con esa inscripcion (decidido el 27 oct
# 2026): rechazada, cerrada sola o «te han quitado»
_DE_NO_ESTAR = (
    ActivityEventType.ENROLLMENT_REQUEST_CLOSED,
    ActivityEventType.ENROLLMENT_REJECTED,
    ActivityEventType.ENROLLMENT_REMOVED,
    ActivityEventType.ENROLLMENT_NO_PLACE,
    ActivityEventType.TEE_WINDOW_REMOVED,
)

# Lo que se va cuando ya no estas en el torneo: que estas apuntado, tu «ya
# estas inscrito» (C) y tus salidas
_DE_ESTAR_APUNTADO = (
    ActivityEventType.ENROLLED_IN_TOURNAMENT,
    ActivityEventType.ENROLLMENT_CONFIRMED,
)
_SALIDA = ActivityEventType.TEE_TIME_ASSIGNED
# «Has entrado en la franja de las 9:00»: deja de ser cierto al irse o al
# borrarse la franja (revisor, 28 oct 2026)
_PLAZA_DE_LA_ESPERA = ActivityEventType.PLACE_FROM_WAITING_LIST

# Que clase de salida es, para que el cliente no lo deduzca de los nulos
_GRUPO = "TEE_GROUP"
_PARTIDO = "MATCH"

# Lo que dice `Match.result["winner"]`
_EMPATE = "HALVED"

# La clasificacion final de una Ryder: una variante de TOURNAMENT_FINAL_STANDING
# (tabla del 22 oct 2026, I) con este `tournament_type`
_RYDER_CUP = "RYDER_CUP"


@dataclass(frozen=True)
class TournamentRef:
    """Lo que un aviso cuenta de su torneo; el nombre, como era al publicarse."""

    competition_id: str
    name: str
    start_date: date
    end_date: date
    is_public: bool


@dataclass(frozen=True)
class TeeWindowRef:
    """La franja de un stroke play tal como se cuenta: dia, sesion y primera salida."""

    round_id: str
    round_date: date | None
    session_type: str
    # "HH:MM", la primera salida de la franja
    tee_time: str | None


@dataclass(frozen=True)
class MatchOutcome:
    """Un partido de match play terminado, con los bandos y lo que dice su resultado."""

    match_id: str
    played_on: date
    team_a: tuple[UserId, ...]
    team_b: tuple[UserId, ...]
    # "A", "B", "HALVED", o None si se cerro sin ningun hoyo validado
    winner: str | None
    # "3&2", "2UP", "AS", "CONCEDED", "W/O"...
    score: str | None


@dataclass(frozen=True)
class TeeTimeRef:
    """La salida de un jugador en una ronda, tal como se le cuenta."""

    user_id: UserId
    round_date: date
    session_type: str
    # "HH:MM" en stroke play; None en una Ryder, que sale por sesiones
    tee_time: str | None
    partner_ids: tuple[UserId, ...]
    opponent_ids: tuple[UserId, ...]
    match_id: str | None
    # No presentado o retirado: sigue en su grupo, pero su aviso no se toca
    out_of_play: bool = False


def _desenlace(result: "RyderResultRef", bando: str) -> str:
    """WON, LOST o HALVED del equipo `bando` ("A" o "B") por los puntos."""
    mios, suyos = (
        (result.team_a_points, result.team_b_points)
        if bando == "A"
        else (result.team_b_points, result.team_a_points)
    )
    if mios == suyos:
        return "HALVED"
    return "WON" if mios > suyos else "LOST"


def _misma_salida(payload: dict[str, Any], salida: TeeTimeRef) -> bool:
    """
    Si lo publicado cuenta la misma salida: dia, sesion, hora, compañeros y
    rivales. El partido no cuenta: regenerar los mismos emparejamientos crea
    partidos nuevos y, para el jugador, nada cambia.
    """
    return (
        payload.get("round_date") == salida.round_date.isoformat()
        and payload.get("session_type") == salida.session_type
        and payload.get("tee_time") == salida.tee_time
        and set(payload.get("partner_ids") or []) == {str(u.value) for u in salida.partner_ids}
        and set(payload.get("opponent_ids") or []) == {str(u.value) for u in salida.opponent_ids}
    )


@dataclass(frozen=True)
class StandingRef:
    """La fila de un jugador en la clasificacion oficial, tal cual la da la app."""

    user_id: UserId
    position: int | None
    tied: bool
    value: int | None
    status: str


@dataclass(frozen=True)
class RyderResultRef:
    """
    El marcador final de una Ryder, tal cual lo da su leaderboard oficial, y
    quien jugo en cada equipo. A es el equipo 1 (`team_1_name`), B el 2.
    """

    team_a_name: str
    team_b_name: str
    team_a_points: float
    team_b_points: float
    team_a: tuple[UserId, ...]
    team_b: tuple[UserId, ...]


class PublishCompetitionNoticesUseCase:
    """
    Publica, retira y corrige los avisos que salen de una competicion.

    **No decide nada de la competicion**: cuando se llama, la accion ya esta
    guardada, y lo que recibe —el resultado, la clasificacion— es el oficial.
    Aqui solo se decide que aviso sale, para quien y con que detalle.

    **Idempotente**: cada aviso es uno por (jugador, origen, tipo), la misma
    clave unica de los logros, asi que un reintento no duplica nada. El origen
    (`source_match_id`) es lo que hace unico al aviso: la inscripcion para los
    de solicitud, la invitacion para el de invitado, el torneo para el de
    apuntado y la clasificacion final, el partido para su resultado.

    **El interruptor de publicacion** lo aplica `stamp_for_publication`: con
    la publicacion apagada lo de los amigos se guarda oculto, y encenderla
    despues no lo destapa.
    """

    def __init__(
        self,
        social_uow: SocialUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._social_uow = social_uow
        self._user_uow = user_uow
        # Los avisos al móvil, en la transacción que publica (ADR-063)
        self._buzon = buzon

    @asynccontextmanager
    async def _transaccion(self, tambien: Iterable[UserId] = ()) -> AsyncIterator[None]:
        """
        La transacción de Actividad, con los avisos al móvil de lo que en ella se retira:
        el número de quien veía cada aviso baja (ADR-063), y el de `tambien` aunque no se
        retire nada. Se encolan al final, de una vez, antes de confirmar; si algo falla,
        se deshacen con lo demás.
        """
        async with self._social_uow:
            yield
            await avisa_lo_retirado(self._social_uow, self._buzon, tambien)

    # === Inscripcion ===

    async def enrolled(
        self, user_id: UserId, tournament: TournamentRef, enrollment_id: str, accepted_request: bool
    ) -> None:
        """
        Queda inscrito: «te han aceptado» si fue aprobando su solicitud (A1), y
        «X se ha apuntado» para sus amigos si el torneo es publico (B8, B9).
        Inscrito directamente o aceptando una invitacion no hay nada que
        aceptarle: le llega «ya estas inscrito» (ENROLLMENT_CONFIRMED, tabla del
        22 oct 2026, C), uno por torneo, para retirarlo al irse.

        Con una inscripcion reutilizada (release social 2), lo que decia que no
        estaba —rechazada, cerrada, «te han quitado»— se va.
        """
        eventos = []
        if accepted_request:
            eventos.append(
                self._aviso(
                    user_id, ActivityEventType.ENROLLMENT_APPROVED, enrollment_id, tournament
                )
            )
        else:
            eventos.append(
                self._aviso(
                    user_id,
                    ActivityEventType.ENROLLMENT_CONFIRMED,
                    tournament.competition_id,
                    tournament,
                )
            )
        if tournament.is_public:
            eventos.append(
                self._aviso(
                    user_id,
                    ActivityEventType.ENROLLED_IN_TOURNAMENT,
                    tournament.competition_id,
                    tournament,
                )
            )
        await self._publicar(eventos, retirar=(enrollment_id, _DE_NO_ESTAR, user_id))

    async def left(self, user_id: UserId, competition_id: str) -> None:
        """
        Se retira: sus amigos dejan de ver que esta apuntado (B11), el deja de
        ver «ya estas inscrito» (C) y sus salidas de ese torneo se van (G9).
        """
        async with self._transaccion():
            # En fila con las publicaciones de salidas del torneo: una que leyo
            # antes de la baja no puede escribir despues de este borrado
            await self._social_uow.activity_events.lock_scope(competition_id)
            await self._social_uow.activity_events.delete_from_source(
                competition_id, _DE_ESTAR_APUNTADO, user_id
            )
            await self._social_uow.activity_events.delete_for_competition(
                competition_id, [_SALIDA, _PLAZA_DE_LA_ESPERA], user_id
            )
            # Su aviso se fue por la baja, no por un cambio: si vuelve, es nuevo
            await self._social_uow.activity_events.forget_withdrawn_tee_times_of_competition(
                competition_id, user_id
            )

    async def tournament_cancelled(self, competition_id: str) -> None:
        """Torneo cancelado: nadie esta ya apuntado (B11, C) ni tiene salida (G9)."""
        async with self._transaccion():
            await self._social_uow.activity_events.lock_scope(competition_id)
            await self._social_uow.activity_events.delete_from_source(
                competition_id, _DE_ESTAR_APUNTADO
            )
            # Y el «no se puede cerrar» del organizador ya no pide nada (F2, 16 nov)
            await self._social_uow.activity_events.delete_for_competition(
                competition_id,
                [_SALIDA, _PLAZA_DE_LA_ESPERA, ActivityEventType.ENROLLMENT_CLOSE_BLOCKED],
            )
            await self._social_uow.activity_events.forget_withdrawn_tee_times_of_competition(
                competition_id
            )

    async def invited(self, user_id: UserId, tournament: TournamentRef, invitation_id: str) -> None:
        """Le invitan (A3). Uno por invitacion: si se retira, se retira ese."""
        await self._publicar(
            [
                self._aviso(
                    user_id, ActivityEventType.INVITED_TO_TOURNAMENT, invitation_id, tournament
                )
            ]
        )

    async def invitation_withdrawn(self, user_id: UserId, invitation_id: str) -> None:
        """El organizador retira la invitacion: sus avisos desaparecen (A4)."""
        await self._retirar(invitation_id, list(_DE_INVITACION), user_id)

    async def invitation_answered(self, user_id: UserId, invitation_id: str) -> None:
        """
        El invitado la acepta o la rechaza: sus avisos de invitado (y el de «ya
        puedes aceptar») ya no piden nada y desaparecen (tabla del 22 oct 2026, C).
        """
        await self._retirar(invitation_id, list(_DE_INVITACION), user_id)

    async def invitations_closed(self, invitations: Sequence[tuple[UserId, str]]) -> None:
        """
        Invitaciones que se cerraron solas (sin plaza, caducadas o en espera de
        que se reabra): sus avisos de invitado ya no piden nada y desaparecen
        (Agustin, 22 oct 2026). Todas en la misma transaccion.
        """
        if not invitations:
            return
        # Un solo borrado para todo el lote y sus dos tipos, no uno por invitacion. Su
        # número baja aunque no tuvieran aviso: la invitación cuenta por sí misma
        async with self._transaccion(tambien=[user_id for user_id, _ in invitations]):
            await self._social_uow.activity_events.delete_pairs_of(_DE_INVITACION, invitations)

    async def invitations_acceptable_again(
        self, tournament: TournamentRef, invitations: Sequence[tuple[UserId, str]]
    ) -> None:
        """
        Se reabrio la inscripcion y su invitacion, que esperaba, vuelve a estar
        pendiente: «ya puedes aceptar la invitacion a X» (P2, 15 nov 2026). Uno por
        invitacion; si se reabre otra vez, se renueva.
        """
        await self._publicar(
            [
                self._aviso(
                    user_id,
                    ActivityEventType.INVITATION_ACCEPTABLE_AGAIN,
                    invitation_id,
                    tournament,
                )
                for user_id, invitation_id in invitations
            ]
        )

    async def teams_undone_by_entry(
        self,
        organizer_id: UserId,
        player_id: UserId,
        tournament: TournamentRef,
        enrollment_id: str,
        use_real_name: bool = True,
    ) -> None:
        """
        «{X} ha entrado en {Y}: los equipos se han deshecho y hay que volver a
        formarlos», para el organizador (B3, 15 nov 2026). Uno por inscripcion; con
        el nombre que eligio para esa competicion, como «se ha apuntado».
        """
        async with self._user_uow:
            jugador = await self._user_uow.users.find_by_id(player_id)
        extra = {
            "player_id": str(player_id.value),
            "player_name": jugador.display_name_or_legal(use_real_name) if jugador else None,
        }
        await self._publicar(
            [
                self._aviso(
                    organizer_id,
                    ActivityEventType.TEAMS_UNDONE_BY_ENTRY,
                    enrollment_id,
                    tournament,
                    extra,
                )
            ]
        )

    async def requests_closed(
        self, tournament: TournamentRef, requests: Sequence[tuple[UserId, str]]
    ) -> None:
        """Solicitudes que se quedaron sin atender al empezar: «se cerro sin plaza» (A5)."""
        await self._publicar(
            [
                self._aviso(
                    user_id, ActivityEventType.ENROLLMENT_REQUEST_CLOSED, enrollment_id, tournament
                )
                for user_id, enrollment_id in requests
            ]
        )

    async def request_rejected(
        self, user_id: UserId, tournament: TournamentRef, enrollment_id: str
    ) -> None:
        """El organizador la rechaza a mano: un aviso distinto del cierre (A6)."""
        await self._publicar(
            [self._aviso(user_id, ActivityEventType.ENROLLMENT_REJECTED, enrollment_id, tournament)]
        )

    async def removed(self, user_id: UserId, tournament: TournamentRef, enrollment_id: str) -> None:
        """
        El organizador le quita de la competicion: «te ha quitado de X», solo
        para el (N1, release social 2). Sus avisos de estar apuntado los quita
        `left`, que va antes.
        """
        await self._publicar(
            [self._aviso(user_id, ActivityEventType.ENROLLMENT_REMOVED, enrollment_id, tournament)]
        )

    async def joined(
        self,
        organizer_id: UserId,
        player_id: UserId,
        tournament: TournamentRef,
        enrollment_id: str,
        franja: TeeWindowRef | None,
        waiting: bool,
        use_real_name: bool = True,
    ) -> None:
        """
        «Ana se ha apuntado a Copa X», o a la espera de una franja: para el
        organizador (A1, 28 oct 2026). Uno por inscripcion: si vuelve a
        apuntarse, se renueva. Con el nombre que eligió para esa competición,
        como en la lista de inscritos (29 oct 2026): sin él, la tarjeta decía
        «Un jugador».
        """
        async with self._user_uow:
            jugador = await self._user_uow.users.find_by_id(player_id)
        extra = {
            "player_id": str(player_id.value),
            "player_name": jugador.display_name_or_legal(use_real_name) if jugador else None,
            **self._de_la_franja(franja),
            "waiting": waiting,
        }
        # Ha vuelto a entrar: lo que decía que no estaba —rechazada, cerrada, «te
        # han quitado»— se va también si solo espera (revisor, 28 oct 2026)
        await self._publicar(
            [
                self._aviso(
                    organizer_id, ActivityEventType.PLAYER_JOINED, enrollment_id, tournament, extra
                )
            ],
            retirar=(enrollment_id, _DE_NO_ESTAR, player_id),
        )

    async def teams_undone_withdrawn(self, competition_id: str) -> None:
        """
        Se volvieron a formar los equipos: los «X ha entrado en Y: los equipos se
        han deshecho» de esa competición ya no piden nada (B3, Agustín, 15 nov 2026).
        Solo los recibe su organizador.
        """
        async with self._transaccion():
            await self._social_uow.activity_events.delete_for_competition(
                competition_id, [ActivityEventType.TEAMS_UNDONE_BY_ENTRY]
            )

    async def enrollments_closed(self, organizer_id: UserId, tournament: TournamentRef) -> None:
        """
        «Se han cerrado las inscripciones de X»: las cerro el plazo, a las 12:00
        del dia anterior (C5, 15 nov 2026). Para el organizador; uno por torneo.
        """
        await self._publicar(
            [
                self._aviso(
                    organizer_id,
                    ActivityEventType.ENROLLMENTS_CLOSED,
                    tournament.competition_id,
                    tournament,
                )
            ]
        )

    async def close_blocked(
        self, organizer_id: UserId, tournament: TournamentRef, reason: str, players: int
    ) -> None:
        """
        «N jugadores sin franja en X: colócalos y cierra» (o sin hándicap): el
        plazo no pudo cerrarlas (C4, 15 nov 2026). Para el organizador, con el
        motivo y cuántos; uno por torneo.
        """
        await self._publicar(
            [
                self._aviso(
                    organizer_id,
                    ActivityEventType.ENROLLMENT_CLOSE_BLOCKED,
                    tournament.competition_id,
                    tournament,
                    {"reason": reason, "player_count": players},
                )
            ]
        )

    async def enrollments_closed_withdrawn(self, organizer_id: UserId, competition_id: str) -> None:
        """
        Se reabrio al mover el torneo: el «se han cerrado» ya no es cierto; al
        volver a cerrarse llega otro (O2, Agustín, 16 nov 2026).
        """
        await self._retirar(competition_id, [ActivityEventType.ENROLLMENTS_CLOSED], organizer_id)

    async def close_block_withdrawn(self, organizer_id: UserId, competition_id: str) -> None:
        """
        Por fin se cerraron: el «N jugadores sin franja en X» ya no pide nada y
        se retira (C4, Agustín, 15 nov 2026).
        """
        await self._retirar(
            competition_id, [ActivityEventType.ENROLLMENT_CLOSE_BLOCKED], organizer_id
        )

    async def placed_from_waiting_list(
        self, user_id: UserId, tournament: TournamentRef, franja: TeeWindowRef
    ) -> None:
        """
        La lista de espera le da plaza: «has entrado en la franja de las 9:00»
        (A3). Ya juega: como al apuntarse con plaza, «ya estas inscrito» y, en
        una publica, sus amigos ven que se ha apuntado (A2). Esos dos son uno
        por torneo: una segunda plaza no los repite.
        """
        eventos = [
            self._aviso(
                user_id,
                ActivityEventType.PLACE_FROM_WAITING_LIST,
                franja.round_id,
                tournament,
                self._de_la_franja(franja),
            ),
            self._aviso(
                user_id,
                ActivityEventType.ENROLLMENT_CONFIRMED,
                tournament.competition_id,
                tournament,
            ),
        ]
        if tournament.is_public:
            eventos.append(
                self._aviso(
                    user_id,
                    ActivityEventType.ENROLLED_IN_TOURNAMENT,
                    tournament.competition_id,
                    tournament,
                )
            )
        await self._publicar(eventos)

    async def no_place(
        self, tournament: TournamentRef, enrollments: Sequence[tuple[UserId, str]]
    ) -> None:
        """
        Se cerraron las inscripciones y seguian solo en espera: «no hubo plaza
        en X» (A4). Uno por inscripcion; si vuelve a entrar, se va. Tambien a
        quien tenia su invitacion en espera y empezo o se cancelo (P3, 15 nov
        2026): entonces el origen es la invitacion.
        """
        await self._publicar(
            [
                self._aviso(
                    user_id, ActivityEventType.ENROLLMENT_NO_PLACE, enrollment_id, tournament
                )
                for user_id, enrollment_id in enrollments
            ]
        )

    async def window_removed(
        self, user_id: UserId, tournament: TournamentRef, enrollment_id: str, franja: TeeWindowRef
    ) -> None:
        """
        Se borro la franja en cuya espera estaba, la ultima suya, y salio de la
        competicion: «se ha quitado la franja de las 9:00 de X» (28 oct 2026).
        """
        await self._publicar(
            [
                self._aviso(
                    user_id,
                    ActivityEventType.TEE_WINDOW_REMOVED,
                    enrollment_id,
                    tournament,
                    self._de_la_franja(franja),
                )
            ]
        )

    # === Hándicaps con la RFEG ===

    async def handicaps_not_updated(
        self, organizer_id: UserId, tournament: TournamentRef, count: int
    ) -> None:
        """
        «{N} jugadores sin actualizar con la RFEG en X», para el organizador (H2,
        15 nov 2026). Uno por torneo: otra pasada lo renueva con su número.
        """
        await self._publicar(
            [
                self._aviso(
                    organizer_id,
                    ActivityEventType.HANDICAPS_NOT_UPDATED,
                    tournament.competition_id,
                    tournament,
                    {"count": count},
                )
            ]
        )

    async def handicap_not_found(
        self, tournament: TournamentRef, user_ids: Sequence[UserId]
    ) -> None:
        """
        «No hemos encontrado tu hándicap en la RFEG para X», a cada jugador
        español al que la RFEG no encontró (H3, 15 nov 2026). Uno por torneo.
        """
        await self._publicar(
            [
                self._aviso(
                    user_id,
                    ActivityEventType.RFEG_HANDICAP_NOT_FOUND,
                    tournament.competition_id,
                    tournament,
                )
                for user_id in user_ids
            ]
        )

    async def handicaps_not_updated_withdrawn(
        self, organizer_id: UserId, competition_id: str
    ) -> None:
        """Ya no queda nadie sin actualizar: el aviso del organizador se va (D3, 16 nov 2026)."""
        await self._retirar(competition_id, [ActivityEventType.HANDICAPS_NOT_UPDATED], organizer_id)

    async def handicap_not_found_withdrawn(
        self, competition_id: str, user_ids: Sequence[UserId]
    ) -> None:
        """Ya no son no encontrados: su aviso se va (D3, 16 nov 2026)."""
        async with self._transaccion():
            await self._social_uow.activity_events.delete_from_source_for_users(
                competition_id, [ActivityEventType.RFEG_HANDICAP_NOT_FOUND], list(user_ids)
            )

    @staticmethod
    def _de_la_franja(franja: TeeWindowRef | None) -> dict[str, Any]:
        """Lo que un aviso cuenta de su franja; sin franja, todo vacío."""
        return {
            "round_id": franja.round_id if franja else None,
            "round_date": franja.round_date.isoformat() if franja and franja.round_date else None,
            "session_type": franja.session_type if franja else None,
            "tee_time": franja.tee_time if franja else None,
        }

    # === Resultados ===

    async def match_finished(self, tournament: TournamentRef, match: MatchOutcome) -> None:
        """
        Un aviso por jugador con su lado del resultado (C13): ganado, perdido o
        empatado, el tanteo tal cual («3&2», «CONCEDED», «W/O») y contra quien.

        Sin ganador —cerrado sin un solo hoyo validado— no hay nada que contar.
        """
        if match.winner is None:
            return

        jugado = datetime.combine(match.played_on, _MEDIODIA_UTC)
        eventos = []
        for bando, suyos, rivales in (
            ("A", match.team_a, match.team_b),
            ("B", match.team_b, match.team_a),
        ):
            for user_id in suyos:
                payload = {
                    **self._del_torneo(tournament),
                    "outcome": self._lado(match.winner, bando),
                    "score": match.score,
                    "partner_ids": [str(u.value) for u in suyos if u != user_id],
                    "opponent_ids": [str(u.value) for u in rivales],
                }
                eventos.append(
                    ActivityEvent.create(
                        user_id=user_id,
                        type=ActivityEventType.TOURNAMENT_MATCH_RESULT,
                        occurred_at=jugado,
                        source_match_id=match.match_id,
                        payload=payload,
                    )
                )
        await self._publicar(eventos)

    async def final_standings(
        self, tournament: TournamentRef, tournament_type: str, rows: Sequence[StandingRef]
    ) -> None:
        """
        La clasificacion final de cada inscrito (C14): su puesto en la general
        oficial, de cuantos, si lo comparte y su valor (puntos en Stableford,
        golpes respecto al par en Medal). Quien no tiene puesto (NP, NR) lo
        recibe sin el, con su estado.
        """
        terminado = datetime.combine(tournament.end_date, _MEDIODIA_UTC)
        await self._sustituir(
            tournament.competition_id,
            ActivityEventType.TOURNAMENT_FINAL_STANDING,
            [
                ActivityEvent.create(
                    user_id=fila.user_id,
                    type=ActivityEventType.TOURNAMENT_FINAL_STANDING,
                    occurred_at=terminado,
                    source_match_id=tournament.competition_id,
                    payload={
                        **self._del_torneo(tournament),
                        "tournament_type": tournament_type,
                        "position": fila.position,
                        "tied": fila.tied,
                        "total_players": len(rows),
                        "value": fila.value,
                        "status": fila.status,
                    },
                )
                for fila in rows
            ],
        )

    async def ryder_final_result(self, tournament: TournamentRef, result: RyderResultRef) -> None:
        """
        La clasificacion final de una Ryder (tabla del 22 oct 2026, I): a cada
        jugador, si su equipo gano, perdio o empato y con que puntos («tu
        equipo (Europa) gano 15½-12½»).

        **Es TOURNAMENT_FINAL_STANDING con `tournament_type: RYDER_CUP`**, no un
        tipo nuevo: es la misma noticia («como acabo el torneo»), es SELF como
        la de stroke play, y asi reabrir (`reopened`), borrar el torneo y la
        clave unica (jugador, torneo, tipo) la tratan igual sin tocar nada.
        Sustituye lo publicado, como la de stroke play.
        """
        terminado = datetime.combine(tournament.end_date, _MEDIODIA_UTC)
        eventos = [
            ActivityEvent.create(
                user_id=user_id,
                type=ActivityEventType.TOURNAMENT_FINAL_STANDING,
                occurred_at=terminado,
                source_match_id=tournament.competition_id,
                payload={
                    **self._del_torneo(tournament),
                    "tournament_type": _RYDER_CUP,
                    "team_a_name": result.team_a_name,
                    "team_b_name": result.team_b_name,
                    "team_a_points": result.team_a_points,
                    "team_b_points": result.team_b_points,
                    "my_team": bando,
                    "outcome": _desenlace(result, bando),
                },
            )
            for bando, suyos in (("A", result.team_a), ("B", result.team_b))
            for user_id in suyos
        ]
        await self._sustituir(
            tournament.competition_id, ActivityEventType.TOURNAMENT_FINAL_STANDING, eventos
        )

    async def reopened(self, competition_id: str, player_ids: Sequence[UserId] = ()) -> None:
        """
        Se reabre un torneo terminado: su clasificacion final ya no vale (C15).
        Se borra, y al volver a cerrarlo sale la nueva: con la clave unica, la
        vieja impediria publicarla.

        Tambien se retiran sus logros, de la Ryder y de stroke play (L12 y
        decision del 22 oct 2026): al reabrir se puede corregir una tarjeta, y
        el birdie que ya no existe no debe quedarse en el feed. Se encuentran
        por el `competition_id` de su `payload`; los publicados antes de que lo
        llevaran no se pueden encontrar y se quedan.

        `player_ids` son sus inscritos: se bloquean despues del torneo, como
        al publicar, para que nadie compare a medias con lo que se retira.
        """
        async with self._transaccion():
            # En fila con la publicacion de logros del torneo, que toma el
            # mismo candado: un cierre a medio publicar no escribe despues de
            # este borrado (revision del 22 oct 2026)
            await self._social_uow.activity_events.lock_scope(competition_id)
            # Y los de sus jugadores, en el mismo orden que al publicar: retira
            # logros exclusivos que otras publicaciones comparan (22 oct 2026)
            await lock_players(self._social_uow.activity_events, player_ids)
            await self._social_uow.activity_events.delete_from_source(
                competition_id, [ActivityEventType.TOURNAMENT_FINAL_STANDING]
            )
            await self._social_uow.activity_events.delete_for_competition(
                competition_id, [t for t in ActivityEventType if t.is_achievement]
            )

    async def tournament_made_private(self, competition_id: str) -> None:
        """
        El torneo deja de ser publico: sus amigos dejan de ver quien se apunto
        (revision de BE-2). Al reves no se publica nada hacia atras.
        """
        await self._retirar(competition_id, [ActivityEventType.ENROLLED_IN_TOURNAMENT])

    async def tournament_deleted(self, competition_id: str) -> None:
        """
        El torneo se borra: fuera todos sus avisos, sea cual sea su origen
        (inscripcion, invitacion, partido o el propio torneo). Se buscan por el
        `competition_id` que lleva cada uno en el `payload`.
        """
        async with self._transaccion():
            await self._social_uow.activity_events.lock_scope(competition_id)
            await self._social_uow.activity_events.delete_for_competition(
                competition_id, _AVISOS_DE_TORNEO
            )
            await self._social_uow.activity_events.forget_withdrawn_tee_times_of_competition(
                competition_id
            )

    # === Salidas ===

    async def round_deleted(self, competition_id: str, round_id: str) -> None:
        """
        Se borra una ronda: fuera sus avisos de salida, si quedaba alguno, y lo
        apuntado de quien perdio el suyo por un cambio en ella; si no, se
        quedaria huerfano (revisor sin contexto, 22 oct 2026). Con el candado
        del torneo, como las publicaciones de salidas.
        """
        async with self._transaccion():
            eventos = self._social_uow.activity_events
            await eventos.lock_scope(competition_id)
            await eventos.delete_from_source(round_id, [_SALIDA, _PLAZA_DE_LA_ESPERA])
            retirados = await eventos.withdrawn_tee_times(round_id)
            if retirados:
                await eventos.forget_withdrawn_tee_times(round_id, retirados)

    async def tee_times(
        self,
        tournament: TournamentRef,
        round_id: str,
        vigentes: Callable[[], Awaitable[Sequence[TeeTimeRef]]],
    ) -> None:
        """
        Pone los avisos de salida de una ronda al dia con lo que hay en ella
        (G1-G4): a quien entra, «ya tienes salida»; a quien le cambia la hora,
        el dia, los compañeros o los rivales, el aviso nuevo con `changed`; a
        quien sale, se le retira; a quien le queda igual, nada.

        **Se compara con lo publicado, no con la foto de la accion**, y lo que
        hay se relee (`vigentes`) con el torneo bloqueado, en la misma
        transaccion que escribe: dos publicaciones del torneo —y la baja o la
        cancelacion, que toman el mismo candado— se ponen en fila
        y la ultima siempre deja lo de ahora, lleguen en el orden que lleguen
        (revision del 22 oct 2026). Repetirla no cambia nada.

        **Uno por (jugador, ronda)** (G10): el origen es la ronda, y la clave
        unica (jugador, origen, tipo) no admite dos. Sustituir es borrar el
        viejo y publicar el nuevo: sale como aviso nuevo, con su fecha, y cuenta
        como novedad. Todo de una vez: un borrado y una escritura.

        **Quien se queda sin salida por un cambio se recuerda** (prueba de punta
        a punta del 22 oct 2026): reasignar rivales de la Ryder son dos
        `PUT matches/{id}/players`, y entre los dos alguien se queda sin
        partido. Su aviso se retira —puede quedarse asi, y un aviso de un
        partido que ya no es suyo seria falso—, pero se apunta en la misma
        transaccion y con el mismo candado. Si vuelve a tener salida en la
        ronda, su aviso nuevo dice `changed`. Lo olvidan su vuelta, su baja y la
        cancelacion o el borrado del torneo: tras ellas, el siguiente es nuevo.

        **Sin leer usuarios**: es solo suyo, y el interruptor de publicar decide
        lo que ven los amigos, que aqui es nada. Leerlos abriria otra
        transaccion y soltaria el candado antes de escribir.
        """
        async with self._transaccion():
            eventos = self._social_uow.activity_events
            await eventos.lock_scope(tournament.competition_id)
            leidas = await vigentes()
            # Fuera de juego (no presentado, retirado): su aviso, como este
            fuera = {s.user_id for s in leidas if s.out_of_play}
            ahora = {s.user_id: s for s in leidas if not s.out_of_play}
            publicados = {e.user_id: e for e in await eventos.find_from_source(round_id, [_SALIDA])}
            # Quien perdio su aviso de esta ronda por un cambio y no lo recupero
            retirados = await eventos.withdrawn_tee_times(round_id)
            quitar = _a_quitar(publicados, fuera, ahora)
            nuevos = [
                self._salida(
                    tournament,
                    round_id,
                    salida,
                    changed=user_id in publicados or user_id in retirados,
                )
                for user_id, salida in ahora.items()
                if user_id not in publicados or user_id in quitar
            ]
            await _escribir_salidas(
                eventos,
                round_id,
                tournament.competition_id,
                quitar=quitar,
                sin_salida=[user_id for user_id in quitar if user_id not in ahora],
                vuelven=[user_id for user_id in ahora if user_id in retirados],
                nuevos=nuevos,
                publicar=lambda nuevos: publica_y_avisa(self._social_uow, self._buzon, nuevos),
            )

    def _salida(
        self, tournament: TournamentRef, round_id: str, salida: TeeTimeRef, changed: bool
    ) -> ActivityEvent:
        momento = ahora_utc_sin_zona()
        return ActivityEvent.create(
            user_id=salida.user_id,
            type=_SALIDA,
            occurred_at=momento,
            source_match_id=round_id,
            published_at=momento,
            # Solo suyo (SELF): a los amigos no se les enseña nunca
            visible_to_friends=False,
            payload={
                **self._del_torneo(tournament),
                "round_id": round_id,
                "round_date": salida.round_date.isoformat(),
                "session_type": salida.session_type,
                "kind": _GRUPO if salida.match_id is None else _PARTIDO,
                "tee_time": salida.tee_time,
                "partner_ids": [str(u.value) for u in salida.partner_ids],
                "opponent_ids": [str(u.value) for u in salida.opponent_ids],
                "match_id": salida.match_id,
                "changed": changed,
            },
        )

    # === Ayudas ===

    def _aviso(
        self,
        user_id: UserId,
        tipo: ActivityEventType,
        origen: str,
        tournament: TournamentRef,
        extra: dict[str, Any] | None = None,
    ) -> ActivityEvent:
        """Un aviso de torneo para alguien, con lo que se cuenta de él y lo que se añada."""
        return ActivityEvent.create(
            user_id=user_id,
            type=tipo,
            occurred_at=ahora_utc_sin_zona(),
            source_match_id=origen,
            payload={**self._del_torneo(tournament), **(extra or {})},
        )

    @staticmethod
    def _del_torneo(tournament: TournamentRef) -> dict[str, Any]:
        return {
            "competition_id": tournament.competition_id,
            "competition_name": tournament.name,
            "start_date": tournament.start_date.isoformat(),
            "end_date": tournament.end_date.isoformat(),
        }

    @staticmethod
    def _lado(winner: str, bando: str) -> str:
        if winner == _EMPATE:
            return "HALVED"
        return "WON" if winner == bando else "LOST"

    async def _publicar(
        self,
        eventos: list[ActivityEvent],
        retirar: tuple[str, Collection[ActivityEventType], UserId] | None = None,
    ) -> None:
        """
        Publica los avisos; y, si se dice, retira antes otros de un origen y un
        jugador, en la misma transaccion: si publicar falla, no se pierde nada.
        """
        if not eventos and retirar is None:
            return
        # Una fecha para todos y el interruptor de cada uno, de ahora mismo
        eventos = await stamp_for_publication(self._user_uow, eventos)
        async with self._transaccion():
            repo = self._social_uow.activity_events
            # Los que sustituyen a uno igual no vuelven a sonar (se leen antes de borrar)
            renuevan = [e for e in eventos if e.type in _SE_RENUEVAN]
            repetidos = await _repetidos(repo, renuevan)
            if retirar is not None:
                origen, tipos, quien = retirar
                await repo.delete_from_source(origen, tipos, quien)
            # En la misma transaccion: el de antes se va y queda el nuevo
            for evento in renuevan:
                await repo.delete_from_source(evento.source_match_id, [evento.type], evento.user_id)
            await _publica_lo_repetido(self._social_uow, self._buzon, eventos, repetidos)

    async def _sustituir(
        self, origen: str, tipo: ActivityEventType, eventos: list[ActivityEvent]
    ) -> None:
        """
        Borra lo publicado de ese tipo desde ese origen y publica lo nuevo, en
        la misma transaccion: si el borrado al reabrir fallo, la clasificacion
        vieja no puede impedir la nueva (con la clave unica, el alta se la
        saltaria) ni quedar a medias.
        """
        eventos = await stamp_for_publication(self._user_uow, eventos)
        async with self._transaccion():
            repo = self._social_uow.activity_events
            # Volver a cerrar con lo mismo (la misma clasificación) no vuelve a sonar
            repetidos = await _repetidos(repo, eventos)
            await repo.delete_from_source(origen, [tipo])
            await _publica_lo_repetido(self._social_uow, self._buzon, eventos, repetidos)

    async def _retirar(
        self, origen: str, tipos: list[ActivityEventType], user_id: UserId | None = None
    ) -> None:
        """
        Retira esos avisos (de ese usuario, si se dice). Si son de alguien, su número se
        refresca aunque no hubiera nada que retirar: lo que pedían (una invitación, un
        aviso al organizador) cuenta también por sí mismo.
        """
        async with self._transaccion(tambien=[user_id] if user_id is not None else []):
            await self._social_uow.activity_events.delete_from_source(origen, tipos, user_id)


# Lo que puede cambiar sin que el aviso sea otro: los hándicaps sin actualizar de otra
# pasada de la RFEG son el mismo aviso aunque cambie cuántos (solo el número)
_NO_CUENTAN_PARA_REPETIR = {ActivityEventType.HANDICAPS_NOT_UPDATED: frozenset({"count"})}


def _sin(payload: dict[str, Any], claves: frozenset[str]) -> dict[str, Any]:
    return {k: v for k, v in payload.items() if k not in claves}


async def _repetidos(
    repo: ActivityEventRepositoryInterface, eventos: Sequence[ActivityEvent]
) -> dict[UUID, UUID]:
    """
    De los eventos que van a sustituir a otros, los que dicen lo mismo que el que había
    (mismo jugador, tipo, origen y contenido), con el id del que había: se publican igual,
    pero no vuelven a sonar en el móvil (ADR-063). Se leen antes de borrar lo viejo.
    Devuelve, de cada nuevo repetido, el id del que sustituye.
    """
    repetidos: dict[UUID, UUID] = {}
    for origen, tipo in {(e.source_match_id, e.type) for e in eventos}:
        antes = {e.user_id: e for e in await repo.find_from_source(origen, [tipo])}
        ignorar = _NO_CUENTAN_PARA_REPETIR.get(tipo, frozenset())
        for e in eventos:
            viejo = antes.get(e.user_id)
            if (
                e.source_match_id == origen
                and e.type == tipo
                and viejo is not None
                and _sin(viejo.payload, ignorar) == _sin(e.payload, ignorar)
            ):
                repetidos[e.id] = viejo.id
    return repetidos


async def _publica_lo_repetido(
    uow: SocialUnitOfWorkInterface,
    buzon: IBuzonDeAvisos,
    eventos: list[ActivityEvent],
    repetidos: dict[UUID, UUID],
) -> None:
    """
    Publica, sin sonar lo repetido, y pasa a cada evento nuevo las alertas aún por salir
    del que sustituye: su causa sigue ahí (la misma noticia), y no se pierden.
    """
    await publica_y_avisa(uow, buzon, eventos, set(repetidos))
    await buzon.traslada_origenes({str(viejo): str(nuevo) for nuevo, viejo in repetidos.items()})


def _a_quitar(
    publicados: dict[UserId, ActivityEvent],
    fuera: set[UserId],
    ahora: dict[UserId, TeeTimeRef],
) -> list[UserId]:
    """
    Los avisos publicados que ya no cuentan la salida de ahora. El de quien está
    fuera de juego (no presentado, retirado) se queda como está.
    """
    return [
        user_id
        for user_id, evento in publicados.items()
        if user_id not in fuera
        and (user_id not in ahora or not _misma_salida(evento.payload, ahora[user_id]))
    ]


async def _escribir_salidas(
    eventos: ActivityEventRepositoryInterface,
    round_id: str,
    competition_id: str,
    *,
    quitar: list[UserId],
    sin_salida: list[UserId],
    vuelven: list[UserId],
    nuevos: list[ActivityEvent],
    publicar: Callable[[list[ActivityEvent]], Awaitable[list[ActivityEvent]]],
) -> None:
    """Retira, recuerda a quien se queda sin salida, olvida a quien vuelve y publica."""
    if quitar:
        await eventos.delete_from_source_for_users(round_id, [_SALIDA], quitar)
    if sin_salida:
        await eventos.remember_withdrawn_tee_times(round_id, competition_id, sin_salida)
    if vuelven:
        await eventos.forget_withdrawn_tee_times(round_id, vuelven)
    if nuevos:
        await publicar(nuevos)
