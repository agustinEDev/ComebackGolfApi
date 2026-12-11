"""
Lo que Actividad publica, avisado al móvil (ADR-063, tabla del dueño del 4 dic 2026).

**El único sitio donde Actividad encola avisos**: los casos de uso que publican eventos
escriben con `publica_y_avisa` en lugar de `add_many`, dentro de su transacción. Solo
avisan los eventos que entraron de verdad (un reintento que la clave única se salta no
vuelve a sonar).

- **ALERT** a su destinatario: los avisos que son asunto suyo (invitación, inscripción,
  salida, resultado, avisos al organizador), con los datos de su texto y su ruta.
- Una alerta lleva su evento como origen: si el evento se retira antes de enviarla (o
  hay un bloqueo de después), ya no suena. Y un aviso que sustituye a otro igual (se
  vuelve a publicar lo mismo) no vuelve a sonar: solo el número (`repetidos`).
- **BADGE** a su autor por lo demás que ve de sí mismo (sus logros: sin sonido, decisión
  del dueño), y a cada amigo por lo que ven los amigos (audiencia FRIENDS o BOTH, si se
  publicó visible). Sin actor (un BADGE no lo lleva): solo refresca su número, que ya
  no cuenta lo de quien le bloqueó.
- **Lo retirado** (un aviso que ya no pide nada, lo de un torneo que se cancela o se
  reabre): BADGE a quien lo veía, su autor o sus amigos, porque su número baja. El
  repositorio apunta lo que borra y `avisa_lo_retirado` lo encola.
- **Quien terminó la partida rápida** («Terminar») no recibe la ALERT de cómo acabó: solo
  el número (`silenciados`, decisión del dueño del 4 dic 2026).
"""

from collections.abc import Collection, Iterable, Sequence
from typing import Any
from uuid import UUID

from src.modules.social.domain.entities.activity_event import ActivityEvent
from src.modules.social.domain.repositories.activity_event_repository_interface import (
    WithdrawnEvent,
)
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.social.domain.value_objects.activity_audience import audience_of
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos
from src.modules.user.domain.value_objects.aviso_push import (
    MAX_LONGITUD_DE_UN_DATO,
    AvisoPush,
    PushKind,
    PushReason,
    PushSource,
)
from src.modules.user.domain.value_objects.user_id import InvalidUserIdError, UserId

# Los que suenan (caso 1-4 y 6 de la tabla): asunto de su destinatario
SUENAN = frozenset(
    {
        ActivityEventType.INVITED_TO_TOURNAMENT,
        ActivityEventType.INVITATION_ACCEPTABLE_AGAIN,
        ActivityEventType.ENROLLMENT_APPROVED,
        ActivityEventType.ENROLLMENT_REJECTED,
        ActivityEventType.ENROLLMENT_REQUEST_CLOSED,
        ActivityEventType.ENROLLMENT_REMOVED,
        ActivityEventType.ENROLLMENT_CONFIRMED,
        ActivityEventType.PLACE_FROM_WAITING_LIST,
        ActivityEventType.ENROLLMENT_NO_PLACE,
        ActivityEventType.TEE_TIME_ASSIGNED,
        ActivityEventType.TEE_WINDOW_REMOVED,
        ActivityEventType.TOURNAMENT_MATCH_RESULT,
        ActivityEventType.TOURNAMENT_FINAL_STANDING,
        ActivityEventType.QUICK_MATCH_FINISHED,
        ActivityEventType.PLAYER_JOINED,
        ActivityEventType.ENROLLMENTS_CLOSED,
        ActivityEventType.ENROLLMENT_CLOSE_BLOCKED,
        ActivityEventType.HANDICAPS_NOT_UPDATED,
        ActivityEventType.RFEG_HANDICAP_NOT_FOUND,
        ActivityEventType.TEAMS_UNDONE_BY_ENTRY,
        ActivityEventType.QUICK_MATCH_REOPENED,
        ActivityEventType.INVITE_LINK_JOINED,
        ActivityEventType.INVITE_LINK_SLOT_CLAIMED,
        ActivityEventType.INVITE_LINK_ENTRY_REQUESTED,
    }
)

# Lo que el texto puede contar, tal cual, del payload del evento
_DEL_PAYLOAD = (
    "competition_id",
    "competition_name",
    "round_date",
    "tee_time",
    "changed",
    "outcome",
    "score",
    "position",
    "total_players",
    "count",
    # El campo de una partida rápida reabierta (API #146): público
    "course_name",
)


# Los avisos del enlace de invitación (ADR-066): su origen no es la partida. Sin
# INVITE_LINK_ENTRY_REQUESTED: solo lo hay en un torneo, cuyo id ya va en el payload
# (`competition_id`, en `_DEL_PAYLOAD`); nunca lleva `quick_match_id`
_DEL_ENLACE = frozenset(
    {ActivityEventType.INVITE_LINK_JOINED, ActivityEventType.INVITE_LINK_SLOT_CLAIMED}
)


def _datos(evento: ActivityEvent) -> dict[str, Any]:
    payload = evento.payload
    datos: dict[str, Any] = {}
    for clave in _DEL_PAYLOAD:
        valor = payload.get(clave)
        if isinstance(valor, bool):
            # Un sí o un no, siempre igual: «1» o «0»
            datos[clave] = "1" if valor else "0"
        elif valor is not None and valor != "":
            datos[clave] = str(valor)[:MAX_LONGITUD_DE_UN_DATO]
    if evento.type is ActivityEventType.TOURNAMENT_MATCH_RESULT:
        datos["match_id"] = evento.source_match_id
    if evento.type in (
        ActivityEventType.QUICK_MATCH_FINISHED,
        ActivityEventType.QUICK_MATCH_REOPENED,
    ):
        datos["quick_match_id"] = evento.source_match_id
    if evento.type in _DEL_ENLACE and evento.payload.get("quick_match_id"):
        # Su origen no es la partida (es uno por jugador): la partida va en el payload
        datos["quick_match_id"] = str(evento.payload["quick_match_id"])
    return datos


def _actor(evento: ActivityEvent) -> UserId | None:
    """Quien causó el aviso, si lo dice: el jugador que se apuntó, el creador que reabrió."""
    jugador = evento.payload.get("player_id")
    try:
        return UserId(str(jugador)) if jugador else None
    except (InvalidUserIdError, ValueError):
        # Un id mal formado no puede deshacer la publicación: el aviso, sin actor
        return None


def alerta_del_evento(evento: ActivityEvent) -> AvisoPush:
    """La alerta de un evento que suena: su motivo, sus datos, su actor y su origen."""
    return AvisoPush.alerta(
        evento.user_id,
        PushReason(evento.type.value),
        _datos(evento),
        actor_id=_actor(evento),
        source=(PushSource.ACTIVITY_EVENT, str(evento.id)),
    )


async def avisos_de_los_eventos(
    uow: SocialUnitOfWorkInterface,
    eventos: Sequence[ActivityEvent],
    repetidos: Collection[UUID] = (),
    silenciados: Collection[UserId] = (),
) -> list[AvisoPush]:
    """
    Los avisos de unos eventos recién publicados, con la unidad de trabajo abierta. Los de
    `repetidos` (sustituyen a uno igual) y los de los usuarios `silenciados` no suenan: su
    número, sí.
    """
    avisos: list[AvisoPush] = []
    # Los amigos de todos los autores que los tienen que ver, en una sola consulta
    autores = {
        e.user_id for e in eventos if audience_of(e.type).seen_by_friends and e.visible_to_friends
    }
    amigos_de = await uow.friendships.find_friend_ids_of_many(autores) if autores else {}
    for evento in eventos:
        publico = audience_of(evento.type)
        if (
            evento.type in SUENAN
            and evento.id not in repetidos
            and evento.user_id not in silenciados
        ):
            avisos.append(alerta_del_evento(evento))
        elif publico.seen_by_author:
            avisos.append(AvisoPush.numero(evento.user_id))
        if publico.seen_by_friends and evento.visible_to_friends:
            avisos.extend(AvisoPush.numero(amigo) for amigo in amigos_de.get(evento.user_id, []))
    return avisos


async def avisos_de_lo_retirado(
    uow: SocialUnitOfWorkInterface, retirados: Sequence[WithdrawnEvent]
) -> list[AvisoPush]:
    """
    Un BADGE para quien veía cada evento retirado: su autor, sus amigos o los dos. Los
    amigos de todos los autores, en una sola consulta.
    """
    autores = {r.user_id for r in retirados if _lo_ven_sus_amigos(r)}
    amigos_de = await uow.friendships.find_friend_ids_of_many(autores) if autores else {}
    avisos: list[AvisoPush] = []
    for retirado in retirados:
        if audience_of(retirado.type).seen_by_author:
            avisos.append(AvisoPush.numero(retirado.user_id))
        if _lo_ven_sus_amigos(retirado):
            avisos.extend(AvisoPush.numero(amigo) for amigo in amigos_de.get(retirado.user_id, []))
    return avisos


def _lo_ven_sus_amigos(retirado: WithdrawnEvent) -> bool:
    return audience_of(retirado.type).seen_by_friends and retirado.visible_to_friends


async def avisa_lo_retirado(
    uow: SocialUnitOfWorkInterface, buzon: IBuzonDeAvisos, tambien: Iterable[UserId] = ()
) -> None:
    """
    Encola, en la transacción abierta, el número de quien veía lo que se acaba de retirar
    y el de `tambien` (a quien le cambia aunque no hubiera nada en Actividad), de una vez.
    """
    await avisa_de_lo_nuevo(uow, buzon, (), tambien=tambien)


async def publica_y_avisa(
    uow: SocialUnitOfWorkInterface,
    buzon: IBuzonDeAvisos,
    eventos: list[ActivityEvent],
    repetidos: Collection[UUID] = (),
    silenciados: Collection[UserId] = (),
) -> list[ActivityEvent]:
    """
    Publica los eventos y encola sus avisos en la misma transacción (la de `uow`, ya
    abierta), y los de lo que se retiró antes en ella. Devuelve los que entraron.
    """
    nuevos = await uow.activity_events.add_many(eventos) or []
    await avisa_de_lo_nuevo(uow, buzon, nuevos, repetidos, silenciados)
    return nuevos


async def avisa_de_lo_nuevo(
    uow: SocialUnitOfWorkInterface,
    buzon: IBuzonDeAvisos,
    nuevos: Sequence[ActivityEvent],
    repetidos: Collection[UUID] = (),
    silenciados: Collection[UserId] = (),
    tambien: Iterable[UserId] = (),
) -> None:
    """
    Encola los avisos de lo que acaba de entrar (lo publique quien lo publique), el número
    de quien veía lo que se retiró antes en la transacción y el de `tambien`, todo en una vez.
    """
    retirados = uow.activity_events.pop_withdrawn()
    avisos = [AvisoPush.numero(user_id) for user_id in tambien]
    if retirados:
        avisos += await avisos_de_lo_retirado(uow, retirados)
    if nuevos:
        avisos += await avisos_de_los_eventos(uow, nuevos, repetidos, silenciados)
    if avisos:
        await buzon.encola(_un_numero_por_usuario(avisos))


def _un_numero_por_usuario(avisos: Sequence[AvisoPush]) -> list[AvisoPush]:
    """Las alertas, todas; el número, uno por usuario (el primero): es el mismo."""
    vistos: set[UserId] = set()
    unicos: list[AvisoPush] = []
    for aviso in avisos:
        if aviso.kind is PushKind.BADGE:
            if aviso.user_id in vistos:
                continue
            vistos.add(aviso.user_id)
        unicos.append(aviso)
    return unicos
