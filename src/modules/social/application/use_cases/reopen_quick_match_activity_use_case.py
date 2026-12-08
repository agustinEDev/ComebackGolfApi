"""Caso de Uso: lo que pasa en Actividad cuando se reabre una partida rápida (API #146)."""

from src.modules.social.application.avisos_de_actividad import avisa_de_lo_nuevo
from src.modules.social.application.dto.quick_match_reopening_dto import (
    ReopenQuickMatchActivityRequestDTO,
    ReopenQuickMatchActivityResponseDTO,
)
from src.modules.social.application.exclusive_achievements import lock_players
from src.modules.social.domain.entities.activity_event import ActivityEvent
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos
from src.modules.user.domain.value_objects.user_id import UserId


class ReopenQuickMatchActivityUseCase:
    """
    Al reabrir una partida rápida (ADR-065), en la transacción que la reabre:

    - Retira de TODOS sus jugadores lo que publicó: cómo acabó y sus logros (también
      el «campo nuevo», que no se cede: vuelve al terminarla, `keep_only_the_oldest`).
      Los logros dejan su apunte, así que vuelven con su fecha y lo que estaba oculto,
      oculto. Lo de un torneo con ese mismo origen no se toca.
    - Sustituye el aviso «X ha reabierto la partida» de una reapertura anterior por
      el nuevo, para los avisados.
    - Encola una vez: la alerta de cada avisado (con el creador de actor: un bloqueo
      la quita) y el número de todos los jugadores, que ahora tienen una partida más
      en juego y lo retirado de menos.

    Como `ForgetQuickMatchActivityUseCase`: no abre su unidad de trabajo (confirmaría
    a media transacción) y deja pasar los fallos. Toma los candados de los jugadores
    después del de la partida, el orden de siempre.
    """

    def __init__(self, social_uow: SocialUnitOfWorkInterface, buzon: IBuzonDeAvisos):
        self._social_uow = social_uow
        self._buzon = buzon

    async def execute(
        self, request: ReopenQuickMatchActivityRequestDTO
    ) -> ReopenQuickMatchActivityResponseDTO:
        players = [UserId(p) for p in request.players]
        quick_match_id = request.quick_match_id
        reopened_at = request.reopened_at
        repo = self._social_uow.activity_events
        await lock_players(repo, players)
        # Los avisos «reabierta» de antes, por jugador: sus alertas aún por salir (las horas
        # de silencio) pasan a los nuevos. Si no, al borrarlos se descartarían y, con el
        # límite diario, los nuevos solo moverían el número (CodeRabbit)
        previos = {
            e.user_id: str(e.id)
            for e in await repo.find_from_source(
                quick_match_id, [ActivityEventType.QUICK_MATCH_REOPENED]
            )
        }
        tipos = [t for t in ActivityEventType if t.may_come_from_a_quick_match]
        retirados = await repo.delete_from_source(
            quick_match_id, tipos, only_from_quick_matches=True
        )

        payload = {
            "golf_course_id": request.golf_course_id,
            "course_name": request.course_name,
            "player_id": str(request.creator_id),
            "player_name": request.creator_name,
            "reopened_at": reopened_at.isoformat(),
        }
        avisos = [
            ActivityEvent.create(
                user_id=user_id,
                type=ActivityEventType.QUICK_MATCH_REOPENED,
                occurred_at=reopened_at,
                source_match_id=quick_match_id,
                published_at=reopened_at,
                payload={k: v for k, v in payload.items() if v is not None},
            )
            for user_id in (UserId(n) for n in request.notified)
        ]
        nuevos = await repo.add_many(avisos) if avisos else []
        traslados = {previos[e.user_id]: str(e.id) for e in nuevos if e.user_id in previos}
        if traslados:
            await self._buzon.traslada_origenes(traslados)
        await avisa_de_lo_nuevo(self._social_uow, self._buzon, nuevos, tambien=players)
        return ReopenQuickMatchActivityResponseDTO(withdrawn=retirados, notices=len(nuevos))
