"""Caso de Uso: Crear una Partida Rapida."""

from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.dto.quick_match_dto import (
    CreateQuickMatchRequestDTO,
    CreateQuickMatchResponseDTO,
)
from src.modules.quick_match.application.exceptions import QuickMatchIdTakenError
from src.modules.quick_match.application.mappers.quick_match_mapper import QuickMatchDTOMapper
from src.modules.quick_match.application.services.roster_checks import check_course_and_tees
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.user.application.services.cuenta_activa import bloquea_la_cuenta_activa
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.play_mode import PlayMode
from src.shared.domain.value_objects.scoring_format import ScoringFormat


class CreateQuickMatchUseCase:
    """Crea una partida rapida con el usuario actual como creador y primer participante."""

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        golf_course_uow: GolfCourseUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
    ):
        self._uow = uow
        self._golf_course_uow = golf_course_uow
        self._user_uow = user_uow

    async def execute(self, request: CreateQuickMatchRequestDTO) -> CreateQuickMatchResponseDTO:
        """
        La partida creada, sin empezar. Con el id de la web (ADR-067), un reintento devuelve
        la misma sin crear otra (`created` false), también si dos se cruzan; con el de la de
        otro creador, 409.

        Raises:
            QuickMatchIdTakenError: Si ese id es de una partida de otro
        """
        creator_id = UserId(request.creator_id)
        if request.quick_match_id is not None:
            ya = await self._la_que_hay(QuickMatchId(request.quick_match_id), creator_id)
            if ya is not None:
                return ya
        golf_course_id = GolfCourseId(request.golf_course_id)
        creator_tee_color = (
            TeeColor(request.creator_tee_color) if request.creator_tee_color else None
        )
        creator_tee_gender = (
            Gender(request.creator_tee_gender) if request.creator_tee_gender else None
        )

        await check_course_and_tees(
            self._golf_course_uow, golf_course_id, [(creator_tee_color, creator_tee_gender)]
        )

        quick_match = QuickMatch.create(
            id=(
                QuickMatchId(request.quick_match_id)
                if request.quick_match_id is not None
                else QuickMatchId.generate()
            ),
            creator_id=UserId(request.creator_id),
            golf_course_id=golf_course_id,
            match_format=MatchFormat(request.match_format) if request.match_format else None,
            scoring_format=(
                ScoringFormat(request.scoring_format) if request.scoring_format else None
            ),
            name=request.name,
            allowance_percentage=request.allowance_percentage,
            play_mode=PlayMode(request.play_mode),
            creator_tee_color=creator_tee_color,
            creator_tee_gender=creator_tee_gender,
            from_wizard=request.from_wizard,
        )

        try:
            async with self._uow:
                # Su cuenta, activa y bloqueada hasta guardar (ADR-059)
                await bloquea_la_cuenta_activa(self._user_uow.users, quick_match.creator_id)
                await self._uow.quick_matches.add(quick_match)
        except Exception:
            # Dos reintentos que se cruzan con el mismo id: la otra la guardó antes. Si es
            # suya, la misma; si no está, el error era otro y sigue su camino
            ya = await self._la_que_hay(quick_match.id, creator_id)
            if ya is None:
                raise
            return ya

        return CreateQuickMatchResponseDTO(
            quick_match=await QuickMatchDTOMapper.to_response_dto(
                quick_match, self._user_uow, requester_id=creator_id
            ),
            created=True,
        )

    async def _la_que_hay(
        self, quick_match_id: QuickMatchId, creator_id: UserId
    ) -> CreateQuickMatchResponseDTO | None:
        """La partida con ese id si ya existe (`created` false); de otro creador, 409."""
        async with self._uow:
            ya = await self._uow.quick_matches.find_by_id(quick_match_id)
        if ya is None:
            return None
        if ya.creator_id != creator_id:
            raise QuickMatchIdTakenError(f"Quick match id already in use: {quick_match_id}")
        return CreateQuickMatchResponseDTO(
            quick_match=await QuickMatchDTOMapper.to_response_dto(
                ya, self._user_uow, requester_id=creator_id
            ),
            created=False,
        )
