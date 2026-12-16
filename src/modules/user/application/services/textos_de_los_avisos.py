"""
Los textos de los avisos al móvil y la ruta interna que abren (ADR-063, tabla del 4 dic).

Se redactan al enviar, en el idioma del usuario, con el motivo y los datos de la cola.
Nunca llevan un hándicap, un correo ni el motivo de una denuncia: solo lo que dicen los
datos (de una lista cerrada, `AvisoPush`) y el nombre con el que la app pinta a quien lo
causa. La ruta es interna (la app la comprueba contra las suyas) y lleva a donde se
actúa sobre el aviso (decisión del dueño): la invitación, a las invitaciones; la salida,
al horario; un resultado, a su partida; lo demás, a la competición.

**El idioma** (ADR-064): el que guarda la cuenta; sin él (las cuentas de antes), el del
país (español en España y los países de habla hispana, y sin país; inglés en los demás).
**La zona** de las horas de silencio: la que guarda la cuenta; sin ella, la de Madrid.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from src.modules.user.domain.value_objects.aviso_push import PushReason

RUTA_DE_ACTIVIDAD = "/feed"
RUTA_DE_INVITACIONES = "/player/invitations"
RUTA_DE_AMIGOS = "/friends"

# Los países de habla hispana (ISO 3166-1 alfa-2): ahí, en español
PAISES_EN_ESPANOL = frozenset(
    {
        "ES", "AR", "BO", "CL", "CO", "CR", "CU", "DO", "EC", "SV", "GQ", "GT", "HN",
        "MX", "NI", "PA", "PY", "PE", "PR", "UY", "VE", "AD",
    }
)  # fmt: skip

DIAS = {
    "es": ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
}


@dataclass(frozen=True)
class Redaccion:
    """Lo que dice un aviso y a dónde lleva."""

    cuerpo: str
    ruta: str


def idioma_del_pais(country_code: str | None) -> str:
    """«es» sin país o en uno de habla hispana; «en» en los demás."""
    if country_code is None or country_code.upper() in PAISES_EN_ESPANOL:
        return "es"
    return "en"


def idioma_de_la_cuenta(language: str | None, country_code: str | None) -> str:
    """El idioma que guarda la cuenta; sin él, el de su país (ADR-064)."""
    if language is not None and language in DIAS:
        return language
    return idioma_del_pais(country_code)


# «09:10» o «09:10:00», solo con cifras ASCII (isdigit admite otras de Unicode), de 0 a 23
_HORA = re.compile(r"([01]?[0-9]|2[0-3]):([0-5][0-9])(?::[0-5][0-9])?")
# Algo con forma de correo, que nunca sale en un aviso (aunque lo lleve un nombre)
_CORREO = re.compile(r"\S+@\S+\.\S+")


def _hora(tee_time: str | None) -> str | None:
    """«09:10» → «9:10»; None si no hay o no se entiende."""
    encaja = _HORA.fullmatch(tee_time or "")
    if encaja is None:
        return None
    return f"{int(encaja.group(1))}:{encaja.group(2)}"


def _sin_correos(texto: str | None) -> str | None:
    """El texto sin nada con forma de correo; vacío, None."""
    if not texto:
        return None
    limpio = " ".join(_CORREO.sub(" ", texto).split())
    return limpio or None


def _dia(round_date: str | None, idioma: str) -> str | None:
    try:
        return DIAS[idioma][date.fromisoformat(round_date).weekday()] if round_date else None
    except ValueError:
        return None


def _cuando(datos: Mapping[str, str], idioma: str) -> str:
    """«: sábado 9:10», «: sábado» o nada, según lo que se sepa."""
    partes = [p for p in (_dia(datos.get("round_date"), idioma), _hora(datos.get("tee_time"))) if p]
    return f": {' '.join(partes)}" if partes else ""


def _ruta(reason: PushReason, datos: Mapping[str, str]) -> str:  # noqa: PLR0911 - una por motivo
    """
    Donde se actúa sobre el aviso (decisión del dueño): la invitación, en las
    invitaciones; la salida o la franja, en el horario del torneo; un resultado, en su
    partida; lo demás, en la competición. Sin sus datos, Actividad.
    """
    competicion = datos.get("competition_id")
    if reason in (PushReason.INVITED_TO_TOURNAMENT, PushReason.INVITATION_ACCEPTABLE_AGAIN):
        return RUTA_DE_INVITACIONES
    if reason is PushReason.FRIEND_REQUEST:
        return RUTA_DE_AMIGOS
    if reason is PushReason.RFEG_HANDICAP_NOT_FOUND:
        return "/profile/edit"
    if reason is PushReason.TOURNAMENT_MATCH_RESULT and datos.get("match_id"):
        return f"/player/matches/{datos['match_id']}/scoring"
    if reason in (
        PushReason.QUICK_MATCH_FINISHED,
        PushReason.QUICK_MATCH_REOPENED,
        PushReason.INVITE_LINK_JOINED,
        PushReason.INVITE_LINK_SLOT_CLAIMED,
    ) and datos.get("quick_match_id"):
        return f"/quick-matches/{datos['quick_match_id']}/scoring"
    # INVITE_LINK_ENTRY_REQUESTED no está arriba: solo lo hay en un torneo, y va a la
    # competición, donde se aprueba o rechaza la solicitud (lo de abajo)
    if not competicion:
        return RUTA_DE_ACTIVIDAD
    if reason in (PushReason.TEE_TIME_ASSIGNED, PushReason.TEE_WINDOW_REMOVED):
        return f"/competitions/{competicion}/schedule"
    return f"/competitions/{competicion}"


def _resultado(datos: Mapping[str, str], t: str, idioma: str) -> str:
    tanteo = f" ({datos['score']})" if datos.get("score") else ""
    textos = {
        "es": {
            "WON": f"Has ganado tu partido en {t}{tanteo}",
            "LOST": f"Has perdido tu partido en {t}{tanteo}",
            "HALVED": f"Has empatado tu partido en {t}",
        },
        "en": {
            "WON": f"You won your match in {t}{tanteo}",
            "LOST": f"You lost your match in {t}{tanteo}",
            "HALVED": f"Your match in {t} was halved",
        },
    }[idioma]
    return textos.get(datos.get("outcome", ""), "")


def _puesto(datos: Mapping[str, str], t: str, idioma: str) -> str:
    puesto = datos.get("position")
    if idioma == "es":
        return f"Has quedado {puesto}.º en {t}" if puesto else f"{t} ha terminado"
    return f"You finished #{puesto} in {t}" if puesto else f"{t} has finished"


def _partida_rapida(datos: Mapping[str, str], idioma: str) -> str:
    puesto, total = datos.get("position"), datos.get("total_players")
    if idioma == "es":
        return (
            f"Partida terminada: has quedado {puesto}.º de {total}"
            if puesto and total
            else "Tu partida rápida ha terminado"
        )
    return (
        f"Match finished: you were #{puesto} of {total}"
        if puesto and total
        else "Your quick match has finished"
    )


def _reabierta(datos: Mapping[str, str], idioma: str, actor: str) -> str:
    """«Ana ha reabierto la partida en X» (API #146); sin campo, «vuestra partida rápida»."""
    # El nombre de un campo lo puede escribir quien lo pide: sin un correo
    campo = _sin_correos(datos.get("course_name"))
    if idioma == "es":
        if campo:
            return f"{actor} ha reabierto la partida en {campo}"
        return f"{actor} ha reabierto vuestra partida rápida"
    if campo:
        return f"{actor} has reopened the match at {campo}"
    return f"{actor} has reopened your quick match"


def _por_el_enlace(datos: Mapping[str, str], idioma: str, actor: str, cuantos: int) -> str:
    """
    «Juan se ha unido a Copa con tu enlace» (ADR-066); agrupados, «Juan y 3 más se han
    unido a Copa». Una partida rápida, por su campo; sin él, «tu partida rápida».
    """
    es = idioma == "es"
    torneo = _sin_correos(datos.get("competition_name"))
    campo = _sin_correos(datos.get("course_name"))
    if torneo:
        destino = torneo
    elif campo:
        destino = f"tu partida en {campo}" if es else f"your match at {campo}"
    elif datos.get("quick_match_id"):
        destino = "tu partida rápida" if es else "your quick match"
    else:
        destino = "tu torneo" if es else "your tournament"
    if cuantos > 1:
        otros = cuantos - 1
        return (
            f"{actor} y {otros} más se han unido a {destino}"
            if es
            else f"{actor} and {otros} more joined {destino}"
        )
    return (
        f"{actor} se ha unido a {destino} con tu enlace"
        if es
        else f"{actor} joined {destino} through your link"
    )


def _pide_entrar(datos: Mapping[str, str], idioma: str, actor: str, cuantos: int) -> str:
    """
    «Juan pide entrar en Copa con tu enlace» (ADR-066); agrupados, «Juan y 2 más piden
    entrar en Copa». Sin nombre, «tu torneo». Lleva al torneo, donde se aprueba.
    """
    es = idioma == "es"
    torneo = _sin_correos(datos.get("competition_name")) or (
        "tu torneo" if es else "your tournament"
    )
    if cuantos > 1:
        otros = cuantos - 1
        return (
            f"{actor} y {otros} más piden entrar en {torneo}"
            if es
            else f"{actor} and {otros} more ask to join {torneo}"
        )
    return (
        f"{actor} pide entrar en {torneo} con tu enlace"
        if es
        else f"{actor} asks to join {torneo} through your link"
    )


def _su_hueco(datos: Mapping[str, str], idioma: str, actor: str, cuantos: int) -> str:
    """
    «Juan ha aceptado tu invitación por WhatsApp a tu partida en La Reserva» (ADR-067):
    entró en su hueco con su enlace personal; agrupados, «Juan y 2 más han aceptado …». Sin
    campo, «tu partida rápida».
    """
    es = idioma == "es"
    # Un torneo, por su nombre (la invitación personal, ADR-067)
    torneo = _sin_correos(datos.get("competition_name"))
    campo = _sin_correos(datos.get("course_name"))
    if torneo:
        destino = torneo
    elif datos.get("competition_id"):
        # Sin su nombre (al limpiarlo no queda nada): un torneo, como `_por_el_enlace`
        destino = "tu torneo" if es else "your tournament"
    elif campo:
        destino = f"tu partida en {campo}" if es else f"your match at {campo}"
    else:
        destino = "tu partida rápida" if es else "your quick match"
    if cuantos > 1:
        otros = cuantos - 1
        return (
            f"{actor} y {otros} más han aceptado tu invitación por WhatsApp a {destino}"
            if es
            else f"{actor} and {otros} more accepted your WhatsApp invites to {destino}"
        )
    return (
        f"{actor} ha aceptado tu invitación por WhatsApp a {destino}"
        if es
        else f"{actor} accepted your WhatsApp invite to {destino}"
    )


def _cuerpo(  # noqa: PLR0911 - un texto por motivo, como la tabla
    reason: PushReason, datos: Mapping[str, str], idioma: str, actor: str, cuantos: int
) -> str:
    es = idioma == "es"
    # El nombre de un torneo lo escribe su organizador: sin un correo, aunque lo lleve
    t = _sin_correos(datos.get("competition_name")) or ("tu torneo" if es else "your tournament")
    n = datos.get("count")
    simples = {
        PushReason.INVITED_TO_TOURNAMENT: (
            f"Te han invitado a {t}",
            f"You've been invited to {t}",
        ),
        PushReason.INVITATION_ACCEPTABLE_AGAIN: (
            f"Ya puedes aceptar la invitación a {t}",
            f"You can now accept the invitation to {t}",
        ),
        PushReason.ENROLLMENT_APPROVED: (
            f"Tu inscripción en {t} está aprobada",
            f"Your entry to {t} has been approved",
        ),
        PushReason.ENROLLMENT_REJECTED: (
            f"Tu solicitud para {t} no ha sido aceptada",
            f"Your request to join {t} was not accepted",
        ),
        PushReason.ENROLLMENT_REQUEST_CLOSED: (
            f"Tu solicitud para {t} se ha cerrado",
            f"Your request to join {t} has been closed",
        ),
        PushReason.ENROLLMENT_REMOVED: (
            f"El organizador te ha quitado de {t}",
            f"The organiser has removed you from {t}",
        ),
        PushReason.ENROLLMENT_CONFIRMED: (
            f"Ya estás inscrito en {t}",
            f"You're entered in {t}",
        ),
        PushReason.PLACE_FROM_WAITING_LIST: (
            f"Tienes plaza en {t}",
            f"You've got a place in {t}",
        ),
        PushReason.ENROLLMENT_NO_PLACE: (
            f"No ha habido plaza para ti en {t}",
            f"There was no place for you in {t}",
        ),
        PushReason.TEE_WINDOW_REMOVED: (
            f"Se ha quitado la franja en la que esperabas en {t}",
            f"The tee window you were waiting for in {t} has been removed",
        ),
        PushReason.FRIEND_REQUEST: (
            f"{actor} quiere ser tu amigo",
            f"{actor} wants to be your friend",
        ),
        PushReason.ENROLLMENTS_CLOSED: (
            f"Se han cerrado las inscripciones de {t}",
            f"Entries for {t} are now closed",
        ),
        PushReason.ENROLLMENT_CLOSE_BLOCKED: (
            f"No se han podido cerrar las inscripciones de {t}: revisa los jugadores",
            f"Entries for {t} could not be closed: check the players",
        ),
        PushReason.HANDICAPS_NOT_UPDATED: (
            f"{n} jugadores sin actualizar con la RFEG en {t}"
            if n
            else f"Hay jugadores sin actualizar con la RFEG en {t}",
            f"{n} players not updated with the RFEG in {t}"
            if n
            else f"Some players in {t} are not updated with the RFEG",
        ),
        PushReason.RFEG_HANDICAP_NOT_FOUND: (
            f"No te hemos encontrado en la RFEG para {t}: revisa tu nombre",
            f"We couldn't find you in the RFEG for {t}: check your name",
        ),
        PushReason.TEAMS_UNDONE_BY_ENTRY: (
            f"Ha entrado alguien en {t} y los equipos se han deshecho: vuelve a formarlos",
            f"Someone joined {t} and the teams were undone: form them again",
        ),
    }
    if reason in simples:
        return simples[reason][0 if es else 1]
    if reason is PushReason.TEE_TIME_ASSIGNED:
        cuando = _cuando(datos, idioma)
        if datos.get("changed") == "1":
            return (
                f"Ha cambiado tu salida en {t}{cuando}"
                if es
                else f"Your tee time in {t} has changed{cuando}"
            )
        return f"Tu salida en {t}{cuando}" if es else f"Your tee time in {t}{cuando}"
    if reason is PushReason.PLAYER_JOINED:
        if cuantos > 1:
            return (
                f"{cuantos} jugadores se han apuntado a {t}"
                if es
                else f"{cuantos} players have joined {t}"
            )
        return f"{actor} se ha apuntado a {t}" if es else f"{actor} has joined {t}"
    if reason is PushReason.TOURNAMENT_MATCH_RESULT:
        return _resultado(datos, t, idioma) or (
            f"Tu partido en {t} ha terminado" if es else f"Your match in {t} has finished"
        )
    if reason is PushReason.TOURNAMENT_FINAL_STANDING:
        return _puesto(datos, t, idioma)
    if reason is PushReason.QUICK_MATCH_REOPENED:
        return _reabierta(datos, idioma, actor)
    if reason is PushReason.INVITE_LINK_JOINED:
        return _por_el_enlace(datos, idioma, actor, cuantos)
    if reason is PushReason.INVITE_LINK_SLOT_CLAIMED:
        return _su_hueco(datos, idioma, actor, cuantos)
    if reason is PushReason.INVITE_LINK_ENTRY_REQUESTED:
        return _pide_entrar(datos, idioma, actor, cuantos)
    return _partida_rapida(datos, idioma)


def redacta(
    reason: PushReason,
    datos: Mapping[str, str],
    idioma: str,
    actor: str | None = None,
    cuantos: int = 1,
) -> Redaccion:
    """
    El texto y la ruta de una alerta. `actor`: el nombre de quien la causó (la solicitud
    de amistad, quien se apuntó); `cuantos`: cuántas van juntas en una agrupada.
    """
    idioma = idioma if idioma in DIAS else "es"
    nombre = actor or ("Alguien" if idioma == "es" else "Someone")
    return Redaccion(_cuerpo(reason, datos, idioma, nombre, cuantos), _ruta(reason, datos))


def resumen(cuantas: int, idioma: str) -> Redaccion:
    """Varias alertas de una vez (las de la noche, a las 08:00): una sola, a Actividad."""
    cuerpo = f"Tienes {cuantas} novedades" if idioma != "en" else f"You have {cuantas} new updates"
    return Redaccion(cuerpo, RUTA_DE_ACTIVIDAD)
