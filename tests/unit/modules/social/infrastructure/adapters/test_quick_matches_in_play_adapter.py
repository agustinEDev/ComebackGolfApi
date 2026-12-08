"""
Las partidas rápidas en juego para el número del icono (ADR-063; decisión 6 de ADR-065).

| Caso | Situación                                       | Resultado                       |
|------|-------------------------------------------------|---------------------------------|
| N2   | Dos en juego, una terminada y una en su papelera | total 2, los ids de esas dos    |
| N2   | Ninguna                                         | total 0, sin ids                |
| N2   | Más de MAX_IDS en juego                         | el total entero, MAX_IDS ids    |
"""

from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.infrastructure.persistence.in_memory.in_memory_quick_match_unit_of_work import (
    InMemoryQuickMatchUnitOfWork,
)
from src.modules.social.infrastructure.adapters import quick_matches_in_play_adapter
from src.modules.social.infrastructure.adapters.quick_matches_in_play_adapter import (
    QuickMatchesInPlayAdapter,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.match_format import MatchFormat

pytestmark = pytest.mark.asyncio

ANA = UserId(uuid4())


async def _partida(uow, *, terminar=False, tirar=False, empezar=True) -> QuickMatch:
    qm = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=ANA,
        golf_course_id=GolfCourseId(uuid4()),
        match_format=MatchFormat.SINGLES,
    )
    qm.add_participant(QuickMatchParticipant.for_user(UserId(uuid4())))
    if empezar:
        qm.start([qm.creator_participant_id])
    if terminar or tirar:
        qm.complete()
    if tirar:
        qm.hide_for(qm.creator_participant_id)
    async with uow:
        await uow.quick_matches.add(qm)
    return qm


async def test_n2_total_and_ids_of_the_ones_in_play():
    uow = InMemoryQuickMatchUnitOfWork()
    una = await _partida(uow)
    otra = await _partida(uow)
    await _partida(uow, terminar=True)
    await _partida(uow, tirar=True)
    await _partida(uow, empezar=False)

    en_juego = await QuickMatchesInPlayAdapter(uow).in_play(ANA)

    assert en_juego.total == 2
    assert en_juego.ids == {str(una.id.value), str(otra.id.value)}


async def test_n2_none():
    en_juego = await QuickMatchesInPlayAdapter(InMemoryQuickMatchUnitOfWork()).in_play(ANA)

    assert (en_juego.total, en_juego.ids) == (0, frozenset())


async def test_n2_the_ids_are_capped_but_not_the_total(monkeypatch):
    monkeypatch.setattr(quick_matches_in_play_adapter, "MAX_IDS", 2)
    uow = InMemoryQuickMatchUnitOfWork()
    for _ in range(3):
        await _partida(uow)

    en_juego = await QuickMatchesInPlayAdapter(uow).in_play(ANA)

    assert en_juego.total == 3
    assert len(en_juego.ids) == 2


async def test_n2_only_ids_are_read(monkeypatch):
    """Ids, no entidades: el número se calcula en cada cambio (revisión API #146)."""
    uow = InMemoryQuickMatchUnitOfWork()
    await _partida(uow)

    async def _no(*_a, **_k):
        raise AssertionError("list_for_user carga entidades enteras")

    monkeypatch.setattr(uow.quick_matches, "list_for_user", _no)

    assert (await QuickMatchesInPlayAdapter(uow).in_play(ANA)).total == 1
