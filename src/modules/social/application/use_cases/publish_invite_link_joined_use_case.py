"""Caso de Uso: «Juan se ha unido a X con tu enlace», para el creador (ADR-066)."""

from uuid import NAMESPACE_URL, uuid5

from src.modules.social.application.avisos_de_actividad import alerta_del_evento, publica_y_avisa
from src.modules.social.application.dto.invite_link_joined_dto import (
    PublishInviteLinkJoinedRequestDTO,
)
from src.modules.social.application.exclusive_achievements import lock_players
from src.modules.social.application.publication import stamp_for_publication
from src.modules.social.domain.entities.activity_event import ActivityEvent
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

_TIPO = ActivityEventType.INVITE_LINK_JOINED
_HUECO = ActivityEventType.INVITE_LINK_SLOT_CLAIMED
_SOLICITUD = ActivityEventType.INVITE_LINK_ENTRY_REQUESTED
# Entrar, ocupar un hueco y pedir entrar son el mismo aviso para el creador (mismo
# jugador, mismo destino): uno sustituye al otro y no vuelve a sonar (su alerta pendiente,
# si la hay, pasa a decir lo nuevo)
_LOS_DEL_ENLACE = (_TIPO, _HUECO, _SOLICITUD)


def _es_el_de_esa_solicitud(
    previo: ActivityEvent, request: PublishInviteLinkJoinedRequestDTO
) -> bool:
    """Si el aviso que hay es el «pide entrar» de antes de la admisión que se avisa."""
    admitido_en = request.silent_admitted_at
    return previo.type is _SOLICITUD and (admitido_en is None or previo.published_at <= admitido_en)


def origen_de_la_entrada(target_id: str, player_id: str) -> str:
    """
    El origen del aviso: uno por destino y jugador (la clave única es usuario, origen y
    tipo). Un UUID derivado de los dos, que cabe en la columna (36).
    """
    return str(uuid5(NAMESPACE_URL, f"invite-link:{target_id}:{player_id}"))


class PublishInviteLinkJoinedUseCase:
    """
    Publica el aviso al creador en su transacción y encola su ALERT (con Juan de actor,
    así que un bloqueo la calla al enviarla) agrupada por el destino: varios seguidos
    suenan una vez, «Juan y 3 más». Si el mismo jugador vuelve a entrar, el aviso de antes
    se sustituye y no vuelve a sonar.
    """

    def __init__(
        self,
        social_uow: SocialUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        buzon: IBuzonDeAvisos,
    ):
        self._social_uow = social_uow
        self._user_uow = user_uow
        self._buzon = buzon

    async def execute(self, request: PublishInviteLinkJoinedRequestDTO) -> None:
        creador = UserId(request.creator_id)
        jugador = UserId(request.player_id)
        async with self._user_uow:
            cuenta = await self._user_uow.users.find_by_id(jugador)
        destino = str(request.target_id)
        if request.target_kind == "QUICK_MATCH":
            del_destino = {"quick_match_id": destino, "course_name": request.course_name}
        else:
            del_destino = {"competition_id": destino, "competition_name": request.target_name}
        payload = {
            **del_destino,
            "player_id": str(jugador.value),
            "player_name": cuenta.display_name if cuenta is not None else None,
            # «Juan ha ocupado su hueco» (ADR-066)
            "slot_name": request.slot_name,
            # Entró al apagar la aprobación: se resolvió, cuenta como visto en el número
            # (decisión del dueño, 11 dic 2026)
            "silent": True if request.silent else None,
        }
        origen = origen_de_la_entrada(destino, str(jugador.value))
        # Ocupar un hueco reservado tiene su propio aviso y su texto (ADR-066)
        tipo = _SOLICITUD if request.pending_approval else _HUECO if request.slot_name else _TIPO
        ahora = ahora_utc_sin_zona()
        eventos = await stamp_for_publication(
            self._user_uow,
            [
                ActivityEvent.create(
                    user_id=creador,
                    type=tipo,
                    occurred_at=ahora,
                    source_match_id=origen,
                    payload={k: v for k, v in payload.items() if v is not None},
                )
            ],
        )
        async with self._social_uow:
            repo = self._social_uow.activity_events
            # El candado del creador antes de mirar si ya tenía aviso: dos publicaciones a
            # la vez no leen las dos «no lo tenía» y suenan dos veces
            await lock_players(repo, [creador])
            # Si ya entró antes (salió y vuelve), su aviso se sustituye pero no vuelve a
            # sonar: solo el número (anti acoso, como lo repetido en los torneos)
            previos = [
                e
                for e in await repo.find_from_source(origen, _LOS_DEL_ENLACE)
                if e.user_id == creador
            ]
            # En silencio solo sustituye el «pide entrar» de esa solicitud, de antes de su
            # admisión, bajo el candado del creador: si lo que hay es más nuevo (volvió a
            # pedir, o entró de otra forma), una admisión vieja no lo pisa
            if request.silent and previos and not _es_el_de_esa_solicitud(previos[0], request):
                return
            await repo.delete_from_source(origen, _LOS_DEL_ENLACE, creador)
            repetidos = [e.id for e in eventos] if previos or request.silent else []
            if request.silent and previos:
                # En silencio, con la fecha del que sustituye: ni sube en Actividad ni
                # suena; su alerta pendiente se pierde con él (ya no es verdad)
                for evento in eventos:
                    evento.keep_published_at(previos[0].published_at)
            nuevos = await publica_y_avisa(
                self._social_uow, self._buzon, eventos, repetidos=repetidos
            )
            # La alerta del sustituido que aún no ha salido pasa al nuevo: sin esto se
            # perdería al borrarlo (como en los avisos de los torneos). Si cambia de tipo
            # («pide entrar» y luego «se ha unido»), pasa a decir lo nuevo (motivo, datos,
            # grupo); sin volver a sonar: si ya salió, no hay nada que cambiar
            if previos and nuevos and not request.silent:
                viejo, nuevo = previos[0], nuevos[0]
                if viejo.type is nuevo.type:
                    await self._buzon.traslada_origenes({str(viejo.id): str(nuevo.id)})
                else:
                    await self._buzon.sustituye_alertas({str(viejo.id): alerta_del_evento(nuevo)})
