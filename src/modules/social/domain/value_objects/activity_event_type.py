"""Tipos de evento que se publican en el feed de los amigos."""

from enum import StrEnum


class ActivityEventType(StrEnum):
    """
    Lo que se publica en el feed.

    **Los seis primeros son logros, no actividad.** La diferencia no es de
    matiz: un birdie apetece enseñarlo, y "jugó 108 golpes el martes" no.
    Publicar lo segundo empujaría a la gente a no anotar sus vueltas malas, que
    es justo el sesgo que las estadísticas ya sufren (BE #173).

    **Los demás son avisos** (BE-2, tabla aprobada el 21 oct 2026): de tu
    inscripción y tus resultados (solo tuyos), de que un amigo se apunta a un
    torneo público y de cómo acabó cada uno una partida rápida. Esta última sí
    cuenta una vuelta mala —el último puesto sale— por decisión expresa de
    producto: las partidas rápidas de los amigos, todas, con puesto y puntos.

    Cada tipo nuevo es una decisión de producto y necesita su público en
    `AUDIENCE_BY_TYPE`.
    """

    HOLE_IN_ONE = "HOLE_IN_ONE"
    EAGLE_OR_BETTER = "EAGLE_OR_BETTER"
    BIRDIE = "BIRDIE"
    NEW_COURSE = "NEW_COURSE"
    PERSONAL_BEST = "PERSONAL_BEST"
    FIRST_TOURNAMENT = "FIRST_TOURNAMENT"

    # Avisos de BE-2. Caben en la columna (VARCHAR 30) sin migracion
    ENROLLMENT_APPROVED = "ENROLLMENT_APPROVED"
    INVITED_TO_TOURNAMENT = "INVITED_TO_TOURNAMENT"
    ENROLLMENT_REQUEST_CLOSED = "ENROLLMENT_REQUEST_CLOSED"
    ENROLLMENT_REJECTED = "ENROLLMENT_REJECTED"
    ENROLLED_IN_TOURNAMENT = "ENROLLED_IN_TOURNAMENT"
    TOURNAMENT_MATCH_RESULT = "TOURNAMENT_MATCH_RESULT"
    TOURNAMENT_FINAL_STANDING = "TOURNAMENT_FINAL_STANDING"
    QUICK_MATCH_FINISHED = "QUICK_MATCH_FINISHED"
    # «Ya estás inscrito»: entraste sin solicitud, aceptando una invitacion o
    # inscrito por el organizador (tabla del 22 oct 2026, C)
    ENROLLMENT_CONFIRMED = "ENROLLMENT_CONFIRMED"
    # Tu salida o tu partido en una ronda de torneo (G, tabla del 22 oct 2026)
    TEE_TIME_ASSIGNED = "TEE_TIME_ASSIGNED"
    # «El organizador te ha quitado de X» (release social 2, 27 oct 2026)
    ENROLLMENT_REMOVED = "ENROLLMENT_REMOVED"
    # Inscripcion directa en las publicas (release social 3, 28 oct 2026):
    # «Ana se ha apuntado» para el organizador, «has entrado en la franja de
    # las 9:00» para quien esperaba y «no hubo plaza» al cerrar
    PLAYER_JOINED = "PLAYER_JOINED"
    PLACE_FROM_WAITING_LIST = "PLACE_FROM_WAITING_LIST"
    ENROLLMENT_NO_PLACE = "ENROLLMENT_NO_PLACE"
    # Se borro la franja en cuya espera estaba, la ultima suya, y salio
    TEE_WINDOW_REMOVED = "TEE_WINDOW_REMOVED"
    # Hándicaps sin actualizar con la RFEG (15 nov 2026): «N jugadores sin
    # actualizar con la RFEG en X» para el organizador, y «no hemos encontrado
    # tu hándicap en la RFEG para X» para el jugador español
    HANDICAPS_NOT_UPDATED = "HANDICAPS_NOT_UPDATED"
    RFEG_HANDICAP_NOT_FOUND = "RFEG_HANDICAP_NOT_FOUND"
    # El plazo de inscripcion (15 nov 2026), para el organizador: «se han
    # cerrado las inscripciones de X» y «N jugadores sin franja (o sin
    # hándicap) en X: colócalos y cierra»
    ENROLLMENTS_CLOSED = "ENROLLMENTS_CLOSED"
    ENROLLMENT_CLOSE_BLOCKED = "ENROLLMENT_CLOSE_BLOCKED"
    # Invitaciones con la inscripción cerrada (15 nov 2026): para el invitado,
    # «ya puedes aceptar la invitación» al reabrirse (P2); para el organizador,
    # que alguien entró y los equipos se deshicieron, hay que volver a formarlos (B3)
    INVITATION_ACCEPTABLE_AGAIN = "INVITATION_ACCEPTABLE_AGAIN"
    TEAMS_UNDONE_BY_ENTRY = "TEAMS_UNDONE_BY_ENTRY"
    # «Ana ha reabierto la partida en X» (API #146): para los demás jugadores con
    # cuenta. Se queda al volver a terminarla; otra reapertura lo sustituye
    QUICK_MATCH_REOPENED = "QUICK_MATCH_REOPENED"
    # «Juan se ha unido a X con tu enlace» (ADR-066): para el creador del torneo o la
    # partida rápida. Uno por jugador y destino; si vuelve a entrar, se renueva
    INVITE_LINK_JOINED = "INVITE_LINK_JOINED"
    # «Juan ha ocupado su hueco en tu partida en X» (ADR-066): para el creador de la
    # partida, cuando alguien ocupa con el enlace el hueco que le guardó. Como el de arriba
    INVITE_LINK_SLOT_CLAIMED = "INVITE_LINK_SLOT_CLAIMED"
    # «Juan pide entrar en X con tu enlace» (ADR-066): para el organizador de un torneo
    # cuyo enlace pide aprobar cada entrada. Mientras la solicitud está por aprobar, cuenta
    # como ella en el número del icono
    INVITE_LINK_ENTRY_REQUESTED = "INVITE_LINK_ENTRY_REQUESTED"

    @property
    def is_achievement(self) -> bool:
        """Si es un logro de una vuelta: los de una misma vuelta van en una tarjeta."""
        return self in _ACHIEVEMENTS

    @property
    def keeps_its_place(self) -> bool:
        """
        Si al retirarlo y volver a publicarlo (el mismo jugador, tipo y origen) vuelve
        a su sitio en Actividad, con la fecha de su primera publicación (y oculto si
        lo estaba): los logros (23 oct 2026) y cómo acabó una partida rápida reabierta,
        la termine su creador o se cierre sola (ADR-065, 9 dic 2026). Los demás avisos
        salen como nuevos.
        """
        return self.is_achievement or self is ActivityEventType.QUICK_MATCH_FINISHED

    @property
    def is_per_hole(self) -> bool:
        """Si el logro dice en que hoyos fue (`holes`): lo oculto se recuerda por hoyo."""
        return self in _PER_HOLE

    @property
    def is_exclusive_by_date(self) -> bool:
        """
        «Campo nuevo» y «primer torneo»: uno solo por jugador (y campo), en la
        vuelta mas antigua, que pasa de una vuelta a otra al reabrir o al
        cerrarse una anterior (22 oct 2026).
        """
        return self in _EXCLUSIVE_BY_DATE

    @property
    def may_come_from_a_quick_match(self) -> bool:
        """
        Si un evento de este tipo puede salir de una partida rapida: su «como
        acabo», su «reabierta» (API #146) y los logros (que tambien publica un
        torneo, con `from_tournament` en su `payload`). Lo de una partida lo
        esconde su papelera y se lo lleva su borrado.
        """
        return (
            self in (ActivityEventType.QUICK_MATCH_FINISHED, ActivityEventType.QUICK_MATCH_REOPENED)
            or self.is_achievement
        )

    @classmethod
    def from_string(cls, value: str) -> "ActivityEventType":
        try:
            return cls(value)
        except ValueError as error:
            raise ValueError(f"Unknown activity event type: {value}") from error


_ACHIEVEMENTS = frozenset(
    {
        ActivityEventType.HOLE_IN_ONE,
        ActivityEventType.EAGLE_OR_BETTER,
        ActivityEventType.BIRDIE,
        ActivityEventType.NEW_COURSE,
        ActivityEventType.PERSONAL_BEST,
        ActivityEventType.FIRST_TOURNAMENT,
    }
)

_PER_HOLE = frozenset(
    {ActivityEventType.HOLE_IN_ONE, ActivityEventType.EAGLE_OR_BETTER, ActivityEventType.BIRDIE}
)

_EXCLUSIVE_BY_DATE = frozenset({ActivityEventType.NEW_COURSE, ActivityEventType.FIRST_TOURNAMENT})
