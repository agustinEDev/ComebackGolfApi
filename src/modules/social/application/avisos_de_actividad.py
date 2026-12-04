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
  publicó visible), con el autor como causa: quien le bloqueó no recibe nada.
"""

from collections.abc import Collection, Sequence
from typing import Any
from uuid import UUID

from src.modules.social.domain.entities.activity_event import ActivityEvent
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.social.domain.value_objects.activity_audience import audience_of
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos
from src.modules.user.domain.value_objects.aviso_push import (
    MAX_LONGITUD_DE_UN_DATO,
    AvisoPush,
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
    if evento.type is ActivityEventType.QUICK_MATCH_FINISHED:
        datos["quick_match_id"] = evento.source_match_id
    return datos


def _actor(evento: ActivityEvent) -> UserId | None:
    """Quien causó el aviso, si lo dice: el jugador que se apuntó."""
    jugador = evento.payload.get("player_id")
    try:
        return UserId(str(jugador)) if jugador else None
    except (InvalidUserIdError, ValueError):
        # Un id mal formado no puede deshacer la publicación: el aviso, sin actor
        return None


async def avisos_de_los_eventos(
    uow: SocialUnitOfWorkInterface,
    eventos: Sequence[ActivityEvent],
    repetidos: Collection[UUID] = (),
) -> list[AvisoPush]:
    """
    Los avisos de unos eventos recién publicados, con la unidad de trabajo abierta. Los de
    `repetidos` (sustituyen a uno igual) no suenan: su número, sí.
    """
    avisos: list[AvisoPush] = []
    # Los amigos de todos los autores que los tienen que ver, en una sola consulta
    autores = {
        e.user_id for e in eventos if audience_of(e.type).seen_by_friends and e.visible_to_friends
    }
    amigos_de = await uow.friendships.find_friend_ids_of_many(autores) if autores else {}
    for evento in eventos:
        publico = audience_of(evento.type)
        if evento.type in SUENAN and evento.id not in repetidos:
            avisos.append(
                AvisoPush.alerta(
                    evento.user_id,
                    PushReason(evento.type.value),
                    _datos(evento),
                    actor_id=_actor(evento),
                    source=(PushSource.ACTIVITY_EVENT, str(evento.id)),
                )
            )
        elif publico.seen_by_author:
            avisos.append(AvisoPush.numero(evento.user_id))
        if publico.seen_by_friends and evento.visible_to_friends:
            avisos.extend(AvisoPush.numero(amigo) for amigo in amigos_de.get(evento.user_id, []))
    return avisos


async def publica_y_avisa(
    uow: SocialUnitOfWorkInterface,
    buzon: IBuzonDeAvisos,
    eventos: list[ActivityEvent],
    repetidos: Collection[UUID] = (),
) -> list[ActivityEvent]:
    """
    Publica los eventos y encola sus avisos en la misma transacción (la de `uow`, ya
    abierta). Devuelve los que entraron.
    """
    nuevos = await uow.activity_events.add_many(eventos) or []
    await avisa_de_lo_nuevo(uow, buzon, nuevos, repetidos)
    return nuevos


async def avisa_de_lo_nuevo(
    uow: SocialUnitOfWorkInterface,
    buzon: IBuzonDeAvisos,
    nuevos: Sequence[ActivityEvent],
    repetidos: Collection[UUID] = (),
) -> None:
    """Encola los avisos de lo que acaba de entrar (lo publique quien lo publique)."""
    if nuevos:
        await buzon.encola(await avisos_de_los_eventos(uow, nuevos, repetidos))
