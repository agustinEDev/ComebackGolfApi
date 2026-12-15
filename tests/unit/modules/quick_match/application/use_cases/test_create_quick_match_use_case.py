"""Tests para CreateQuickMatchUseCase."""

from uuid import uuid4

import pytest

from src.modules.golf_course.domain.entities.golf_course import GolfCourse
from src.modules.golf_course.domain.entities.hole import Hole
from src.modules.golf_course.domain.entities.tee import Tee
from src.modules.golf_course.domain.value_objects.course_type import CourseType
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.dto.quick_match_dto import CreateQuickMatchRequestDTO
from src.modules.quick_match.application.exceptions import (
    GolfCourseNotApprovedError,
    GolfCourseNotFoundError,
    InvalidTeeSelectionError,
)
from src.modules.quick_match.application.use_cases.create_quick_match_use_case import (
    CreateQuickMatchUseCase,
)
from src.shared.domain.value_objects.country_code import CountryCode
from src.shared.domain.value_objects.gender import Gender
from tests.unit.modules.quick_match.conftest import create_golf_course, create_user

pytestmark = pytest.mark.asyncio


class TestCreateQuickMatchUseCase:
    async def test_create_success(self, qm_uow, golf_course_uow, user_uow):
        creator = await create_user(user_uow, "creator@test.com")
        golf_course = await create_golf_course(golf_course_uow, creator.id)

        use_case = CreateQuickMatchUseCase(qm_uow, golf_course_uow, user_uow)
        response = (
            await use_case.execute(
                CreateQuickMatchRequestDTO(
                    creator_id=creator.id.value,
                    golf_course_id=golf_course.id.value,
                    match_format="SINGLES",
                )
            )
        ).quick_match

        assert response.status == "PENDING"
        assert response.creator_id == creator.id.value
        assert len(response.participants) == 1
        assert response.participants[0].user_id == creator.id.value

    async def test_create_free_play_success(self, qm_uow, golf_course_uow, user_uow):
        creator = await create_user(user_uow, "creator-freeplay@test.com")
        golf_course = await create_golf_course(golf_course_uow, creator.id)

        use_case = CreateQuickMatchUseCase(qm_uow, golf_course_uow, user_uow)
        response = (
            await use_case.execute(
                CreateQuickMatchRequestDTO(
                    creator_id=creator.id.value,
                    golf_course_id=golf_course.id.value,
                    scoring_format="STABLEFORD",
                )
            )
        ).quick_match

        assert response.match_format is None
        assert response.scoring_format == "STABLEFORD"
        assert response.participants[0].team is None

    async def test_create_with_valid_creator_tee_succeeds(self, qm_uow, golf_course_uow, user_uow):
        creator = await create_user(user_uow, "creator-tee@test.com")
        golf_course = await create_golf_course(golf_course_uow, creator.id)

        use_case = CreateQuickMatchUseCase(qm_uow, golf_course_uow, user_uow)
        response = (
            await use_case.execute(
                CreateQuickMatchRequestDTO(
                    creator_id=creator.id.value,
                    golf_course_id=golf_course.id.value,
                    match_format="SINGLES",
                    creator_tee_color="YELLOW",
                    creator_tee_gender="MALE",
                )
            )
        ).quick_match

        assert response.participants[0].tee_color == "YELLOW"
        assert response.participants[0].tee_gender == "MALE"

    async def test_create_with_creator_tee_not_on_course_raises(
        self, qm_uow, golf_course_uow, user_uow
    ):
        creator = await create_user(user_uow, "creator-badtee@test.com")
        golf_course = await create_golf_course(golf_course_uow, creator.id)

        use_case = CreateQuickMatchUseCase(qm_uow, golf_course_uow, user_uow)
        with pytest.raises(InvalidTeeSelectionError):
            await use_case.execute(
                CreateQuickMatchRequestDTO(
                    creator_id=creator.id.value,
                    golf_course_id=golf_course.id.value,
                    match_format="SINGLES",
                    creator_tee_color="YELLOW",
                    creator_tee_gender="FEMALE",
                )
            )

    async def test_golf_course_not_found_raises(self, qm_uow, golf_course_uow, user_uow):
        creator = await create_user(user_uow, "creator2@test.com")
        use_case = CreateQuickMatchUseCase(qm_uow, golf_course_uow, user_uow)

        with pytest.raises(GolfCourseNotFoundError):
            await use_case.execute(
                CreateQuickMatchRequestDTO(
                    creator_id=creator.id.value,
                    golf_course_id=uuid4(),
                    match_format="SINGLES",
                )
            )

    async def test_unapproved_golf_course_raises(self, qm_uow, golf_course_uow, user_uow):
        creator = await create_user(user_uow, "creator3@test.com")
        holes = [Hole(number=i, par=4, stroke_index=i) for i in range(1, 19)]
        tees = [
            Tee(
                color=TeeColor.WHITE,
                gender=Gender.MALE,
                identifier="White",
                course_rating=72.0,
                slope_rating=130,
            ),
            Tee(
                color=TeeColor.YELLOW,
                gender=Gender.MALE,
                identifier="Yellow",
                course_rating=70.0,
                slope_rating=125,
            ),
        ]
        pending_course = GolfCourse.create(
            name="Pending Golf Club",
            country_code=CountryCode("ES"),
            course_type=CourseType.STANDARD_18,
            creator_id=creator.id,
            tees=tees,
            holes=holes,
        )
        async with golf_course_uow:
            await golf_course_uow.golf_courses.save(pending_course)

        use_case = CreateQuickMatchUseCase(qm_uow, golf_course_uow, user_uow)
        with pytest.raises(GolfCourseNotApprovedError) as fallo:
            await use_case.execute(
                CreateQuickMatchRequestDTO(
                    creator_id=creator.id.value,
                    golf_course_id=pending_course.id.value,
                    match_format="SINGLES",
                )
            )
        # Sin el nombre del campo (auditoría v2, SB-03)
        assert "Pending Golf Club" not in str(fallo.value)
