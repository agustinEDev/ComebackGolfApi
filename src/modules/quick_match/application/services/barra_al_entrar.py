"""
La barra con la que juega quien ocupa un hueco con su enlace personal (ADR-067): la del hueco,
u otra del campo que elija al entrar, solo con la partida sin empezar.
"""

from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.exceptions import (
    InvalidTeeSelectionError,
    TeeLockedError,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.shared.domain.value_objects.gender import Gender

Barra = tuple[TeeColor, Gender | None]


async def barra_elegida(
    campos: GolfCourseUnitOfWorkInterface | None,
    partida: QuickMatch,
    hueco: QuickMatchParticipant,
    tee_color: str | None,
    tee_gender: str | None,
) -> Barra | None:
    """
    La barra que eligió al entrar, si es otra que la del hueco; None si no eligió o es la
    misma. El campo se lee sin `async with`: su commit soltaría los bloqueos de quien llama.

    Raises:
        TeeLockedError: Si es otra y la partida ya empezó (o terminó)
        InvalidTeeSelectionError: Si el campo no la tiene (o no hay con qué mirarlo)
    """
    if tee_color is None:
        return None
    pedida = (TeeColor(tee_color), Gender(tee_gender) if tee_gender else None)
    if (hueco.tee_color, hueco.tee_gender) == pedida:
        return None
    if not partida.status.is_pending():
        raise TeeLockedError("The tee can only change before the quick match starts.")
    campo = (
        await campos.golf_courses.find_by_id(partida.golf_course_id) if campos is not None else None
    )
    if campo is None or not campo.has_tee(*pedida):
        raise InvalidTeeSelectionError(
            f"{pedida[0].value} is not a valid tee for this golf course."
        )
    return pedida
