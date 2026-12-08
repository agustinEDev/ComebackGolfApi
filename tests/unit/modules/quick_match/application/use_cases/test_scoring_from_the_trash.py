"""
Anotar una partida que uno tiene en su papelera (revisión de seguridad, API #146, A01).

Una partida terminada que un jugador tiró y el creador reabrió vuelve a estar en juego,
pero para quien la tiró «no existe» (su detalle da 404). Tampoco puede anotar en ella.

| Caso | Situación                                               | Resultado               |
|------|---------------------------------------------------------|-------------------------|
| S1   | Bea (anotadora) la tiró; anota su hoyo                  | QuickMatchNotFoundError |
| S1   | Bea (anotadora) la tiró; anota el de otro               | QuickMatchNotFoundError |
| S1   | Ana (anotadora, no la tiró) anota                       | Se guarda               |
| S2   | Lo que cubría Bea (su tarjeta incluida)                 | Pasa a quien la ve      |
"""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.quick_match.application.dto.quick_match_dto import (
    SubmitHoleScoreRequestDTO,
    SubmitProxyHoleScoreRequestDTO,
)
from src.modules.quick_match.application.exceptions import QuickMatchNotFoundError
from src.modules.quick_match.application.use_cases.submit_hole_score_use_case import (
    SubmitQuickMatchHoleScoreUseCase,
)
from src.modules.quick_match.application.use_cases.submit_proxy_hole_score_use_case import (
    SubmitProxyHoleScoreUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.services.scoring_coverage_service import (
    ScoringCoverageService,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.scoring_format import ScoringFormat

pytestmark = pytest.mark.asyncio

TERMINADA = datetime(2026, 12, 6, 12, 0)
ANA, BEA = UserId(uuid4()), UserId(uuid4())


async def _reabierta_en_la_papelera_de_bea(qm_uow):
    qm = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=ANA,
        golf_course_id=GolfCourseId(uuid4()),
        scoring_format=ScoringFormat.STABLEFORD,
    )
    qm.add_participant(QuickMatchParticipant.for_user(BEA))
    invitado = QuickMatchParticipant.for_guest("Luis", "Gil")
    qm.add_participant(invitado)
    qm.start([qm.creator_participant_id, ParticipantId(BEA.value)])
    qm.complete(TERMINADA)
    qm.hide_for(ParticipantId(BEA.value))
    qm.reopen(TERMINADA + timedelta(hours=1))
    async with qm_uow:
        await qm_uow.quick_matches.add(qm)
    return qm, invitado


async def test_s1_who_trashed_it_cannot_score_their_own_hole(qm_uow):
    qm, _ = await _reabierta_en_la_papelera_de_bea(qm_uow)

    with pytest.raises(QuickMatchNotFoundError):
        await SubmitQuickMatchHoleScoreUseCase(qm_uow).execute(
            SubmitHoleScoreRequestDTO(
                quick_match_id=qm.id.value, player_user_id=BEA.value, hole_number=1, score=4
            )
        )


async def test_s1_who_trashed_it_cannot_score_for_another(qm_uow):
    qm, invitado = await _reabierta_en_la_papelera_de_bea(qm_uow)

    with pytest.raises(QuickMatchNotFoundError):
        await SubmitProxyHoleScoreUseCase(qm_uow, ScoringCoverageService()).execute(
            SubmitProxyHoleScoreRequestDTO(
                quick_match_id=qm.id.value,
                scorer_user_id=BEA.value,
                target_participant_id=invitado.participant_id.value,
                hole_number=1,
                score=5,
            )
        )


async def test_s1_the_others_keep_scoring(qm_uow):
    qm, _ = await _reabierta_en_la_papelera_de_bea(qm_uow)

    respuesta = await SubmitQuickMatchHoleScoreUseCase(qm_uow).execute(
        SubmitHoleScoreRequestDTO(
            quick_match_id=qm.id.value, player_user_id=ANA.value, hole_number=1, score=4
        )
    )

    assert respuesta.score == 4


async def test_s2_the_card_of_a_hidden_scorer_passes_to_a_visible_scorer(qm_uow):
    """
    CodeRabbit: lo que cubría un anotador que tiene la partida en su papelera (también
    su propia tarjeta) se reparte entre los anotadores que la ven: Ana puede anotar a Bea.
    """
    qm, _ = await _reabierta_en_la_papelera_de_bea(qm_uow)

    respuesta = await SubmitProxyHoleScoreUseCase(qm_uow, ScoringCoverageService()).execute(
        SubmitProxyHoleScoreRequestDTO(
            quick_match_id=qm.id.value,
            scorer_user_id=ANA.value,
            target_participant_id=BEA.value,
            hole_number=1,
            score=5,
        )
    )

    assert respuesta.participant_id == BEA.value


async def test_s2_active_scorers_leave_out_only_who_trashed_it():
    qm = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=ANA,
        golf_course_id=GolfCourseId(uuid4()),
        scoring_format=ScoringFormat.STABLEFORD,
    )
    qm.add_participant(QuickMatchParticipant.for_user(BEA))
    todos = [qm.creator_participant_id, ParticipantId(BEA.value)]
    qm.start(todos)

    assert qm.active_scorer_ids() == todos
    qm.complete(TERMINADA)
    qm.hide_for(ParticipantId(BEA.value))
    qm.reopen(TERMINADA + timedelta(hours=1))

    assert qm.active_scorer_ids() == [qm.creator_participant_id]
