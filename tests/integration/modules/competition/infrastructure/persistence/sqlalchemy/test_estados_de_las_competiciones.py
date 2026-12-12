"""`statuses_of`: el estado de varias competiciones en una lectura ligera (contadores del perfil)."""

from uuid import uuid4

import pytest

from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.infrastructure.persistence.sqlalchemy.competition_repository import (
    SQLAlchemyCompetitionRepository,
)
from tests.integration.modules.competition.infrastructure.persistence.sqlalchemy.test_competition_find_by_id_for_update import (
    _competicion_con_campo,
)
from tests.integration.modules.competition.infrastructure.persistence.sqlalchemy.test_match_repository_for_update import (  # noqa: F401
    creator_id,
    golf_course_id,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_statuses_of_gives_each_existing_one_and_skips_the_missing(
    db_session,
    creator_id,  # noqa: F811
    golf_course_id,  # noqa: F811
):
    """Given tres competiciones; se piden dos y un id que no existe / Then el estado de las dos."""
    una = await _competicion_con_campo(db_session, creator_id, golf_course_id)
    otra = await _competicion_con_campo(db_session, creator_id, golf_course_id)
    # Una que no se pide no sale
    await _competicion_con_campo(db_session, creator_id, golf_course_id)
    repo = SQLAlchemyCompetitionRepository(db_session)

    estados = await repo.statuses_of([una.id, otra.id, CompetitionId(uuid4())])

    assert estados == {una.id: una.status, otra.id: otra.status}
    assert all(isinstance(e, CompetitionStatus) for e in estados.values())
    assert await repo.statuses_of([]) == {}
