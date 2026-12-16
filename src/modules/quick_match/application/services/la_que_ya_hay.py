"""La partida que ya hay con el id que trae la web, de quien la pide (ADR-067, FE #848)."""

from src.modules.quick_match.application.exceptions import QuickMatchIdTakenError
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.user.domain.value_objects.user_id import UserId


async def la_que_ya_hay(
    uow: QuickMatchUnitOfWorkInterface, quick_match_id: QuickMatchId, creator_id: UserId
) -> QuickMatch | None:
    """
    La partida con ese id si ya existe y es de `creator_id` (un reintento), o None. Una regla
    para crear, crear e iniciar, y sus reintentos cruzados.

    Raises:
        QuickMatchIdTakenError: Si ese id es de una partida de otro creador
    """
    async with uow:
        ya = await uow.quick_matches.find_by_id(quick_match_id)
    if ya is not None and ya.creator_id != creator_id:
        raise QuickMatchIdTakenError(f"Quick match id already in use: {quick_match_id}")
    return ya
