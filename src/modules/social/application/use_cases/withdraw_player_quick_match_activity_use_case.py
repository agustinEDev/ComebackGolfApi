"""Caso de Uso: retirar lo que una partida rápida publicó para un jugador (ADR-066)."""

from src.modules.social.application.avisos_de_actividad import avisa_lo_retirado
from src.modules.social.application.dto.withdraw_player_activity_dto import (
    WithdrawPlayerActivityRequestDTO,
    WithdrawPlayerActivityResponseDTO,
)
from src.modules.social.application.exclusive_achievements import lock_players
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos
from src.modules.user.domain.value_objects.user_id import UserId


class WithdrawPlayerQuickMatchActivityUseCase:
    """
    El creador libera el hueco reservado que ocupó un jugador en una partida terminada:
    sale de Actividad lo que ella publicó para él (cómo acabó y sus logros, también su
    «campo nuevo»), y lo de los demás no se toca. Los logros dejan su apunte, como al
    reabrir: si vuelve a ocupar el hueco, vuelven con su fecha.

    Como al reabrir: corre en la transacción de quien llama (no abre su unidad de trabajo)
    y deja pasar los fallos; su número, en la misma cola. El candado del jugador después
    del de la partida, el orden de siempre.
    """

    def __init__(self, social_uow: SocialUnitOfWorkInterface, buzon: IBuzonDeAvisos):
        self._social_uow = social_uow
        self._buzon = buzon

    async def execute(
        self, request: WithdrawPlayerActivityRequestDTO
    ) -> WithdrawPlayerActivityResponseDTO:
        """Dice si tenía por ella su «campo nuevo»: hay que cedérselo después."""
        quick_match_id = request.quick_match_id
        player = UserId(request.player_id)
        repo = self._social_uow.activity_events
        await lock_players(repo, [player])
        campo_nuevo = any(
            e.user_id == player and e.comes_from_a_quick_match
            for e in await repo.find_from_source(quick_match_id, [ActivityEventType.NEW_COURSE])
        )
        tipos = [t for t in ActivityEventType if t.may_come_from_a_quick_match]
        await repo.delete_from_source(quick_match_id, tipos, player, only_from_quick_matches=True)
        await avisa_lo_retirado(self._social_uow, self._buzon, tambien=[player])
        return WithdrawPlayerActivityResponseDTO(had_new_course=campo_nuevo)
