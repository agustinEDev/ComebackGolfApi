"""
El número del icono en las partidas rápidas (ADR-063): empezar o cancelar una partida
encola un BADGE para cada jugador con cuenta, en la misma transacción.
"""

from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.quick_match.application.dto.quick_match_dto import StartQuickMatchRequestDTO
from src.modules.quick_match.application.exceptions import NotQuickMatchCreatorError
from src.modules.quick_match.application.use_cases.cancel_quick_match_use_case import (
    CancelQuickMatchUseCase,
)
from src.modules.quick_match.application.use_cases.start_quick_match_use_case import (
    StartQuickMatchUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.domain.value_objects.aviso_push import PushKind
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.match_format import MatchFormat
from tests.unit.modules.quick_match.conftest import create_user

pytestmark = pytest.mark.asyncio


class BuzonQueApunta:
    def __init__(self):
        self.avisos = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)

    async def traslada_origenes(self, de_a):
        self.traslados = dict(de_a)


async def _partida(qm_uow, creator_id, rival_id):
    qm = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creator_id,
        golf_course_id=GolfCourseId(uuid4()),
        match_format=MatchFormat.SINGLES,
    )
    qm.add_participant(QuickMatchParticipant.for_user(rival_id))
    async with qm_uow:
        await qm_uow.quick_matches.add(qm)
    return qm


async def _empieza(qm_uow, user_uow, buzon, qm, quien):
    await StartQuickMatchUseCase(qm_uow, user_uow, buzon).execute(
        StartQuickMatchRequestDTO(
            quick_match_id=qm.id.value, requester_id=quien.value, scorer_ids=[quien.value]
        )
    )


class TestNumeroDelIconoDeLaPartida:
    async def test_start_badges_every_player_with_an_account(self, qm_uow, user_uow):
        """
        Given: Una partida de Ana contra Luis
        When: Ana la empieza
        Then: Un BADGE para cada uno, sin actor (solo refresca su número)
        """
        ana = await create_user(user_uow, "ana-badge@test.com")
        luis = UserId(uuid4())
        qm = await _partida(qm_uow, ana.id, luis)
        buzon = BuzonQueApunta()

        await _empieza(qm_uow, user_uow, buzon, qm, ana.id)

        assert {(a.user_id, a.kind, a.actor_id) for a in buzon.avisos} == {
            (ana.id, PushKind.BADGE, None),
            (luis, PushKind.BADGE, None),
        }

    async def test_start_refused_queues_nothing(self, qm_uow, user_uow):
        """
        Given: Una partida de Ana
        When: Luis intenta empezarla
        Then: Se niega y no se encola nada
        """
        ana = await create_user(user_uow, "ana-badge2@test.com")
        luis = UserId(uuid4())
        qm = await _partida(qm_uow, ana.id, luis)
        buzon = BuzonQueApunta()

        with pytest.raises(NotQuickMatchCreatorError):
            await _empieza(qm_uow, user_uow, buzon, qm, luis)

        assert buzon.avisos == []

    async def test_cancel_badges_every_player(self, qm_uow, user_uow):
        """
        Given: Una partida en juego de Ana contra Luis
        When: Ana la cancela
        Then: Un BADGE para cada uno
        """
        ana = await create_user(user_uow, "ana-badge3@test.com")
        luis = UserId(uuid4())
        qm = await _partida(qm_uow, ana.id, luis)
        await _empieza(qm_uow, user_uow, BuzonQueApunta(), qm, ana.id)
        buzon = BuzonQueApunta()

        await CancelQuickMatchUseCase(qm_uow, user_uow, buzon).execute(
            str(qm.id.value), str(ana.id.value)
        )

        assert {a.user_id for a in buzon.avisos} == {ana.id, luis}


class TestQuienTermina:
    async def test_complete_passes_who_pressed_finish_to_the_publication(self, qm_uow, user_uow):
        """
        Given: Una partida en juego de Ana contra Luis
        When: Ana pulsa «Terminar»
        Then: La publicación sabe que la terminó Ana (para no sonarle, ADR-063)
        """
        from src.modules.quick_match.application.use_cases.complete_quick_match_use_case import (
            CompleteQuickMatchUseCase,
        )

        class Publicador:
            def __init__(self):
                self.llamadas = []

            async def publish(self, quick_match_id, published_at=None, finished_by=None):
                self.llamadas.append((quick_match_id, finished_by))
                return 0

        ana = await create_user(user_uow, "ana-termina@test.com")
        qm = await _partida(qm_uow, ana.id, UserId(uuid4()))
        await _empieza(qm_uow, user_uow, BuzonQueApunta(), qm, ana.id)
        publicador = Publicador()

        await CompleteQuickMatchUseCase(qm_uow, user_uow, publicador).execute(
            str(qm.id.value), str(ana.id.value)
        )

        assert publicador.llamadas == [(str(qm.id.value), ana.id)]

    async def test_complete_badges_every_player_even_without_events(self, qm_uow, user_uow):
        """
        Given: Una partida en juego de Ana contra Luis, sin un golpe (no publica nada)
        When: Ana pulsa «Terminar»
        Then: Un BADGE para cada uno en la transacción del fin: una partida menos en juego
              (el punto gemelo de la decisión 9, API #146)
        """
        from src.modules.quick_match.application.use_cases.complete_quick_match_use_case import (
            CompleteQuickMatchUseCase,
        )

        ana = await create_user(user_uow, "ana-termina2@test.com")
        luis = UserId(uuid4())
        qm = await _partida(qm_uow, ana.id, luis)
        await _empieza(qm_uow, user_uow, BuzonQueApunta(), qm, ana.id)
        buzon = BuzonQueApunta()

        await CompleteQuickMatchUseCase(qm_uow, user_uow, None, buzon).execute(
            str(qm.id.value), str(ana.id.value)
        )

        assert {(a.user_id, a.kind) for a in buzon.avisos} == {
            (ana.id, PushKind.BADGE),
            (luis, PushKind.BADGE),
        }
