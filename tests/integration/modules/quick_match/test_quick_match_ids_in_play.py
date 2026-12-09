"""
`list_ids_for_user` en Postgres (revisión de seguridad, API #146): los ids de las
partidas en juego de un jugador para el número del icono, sin cargar las partidas.

| Caso | Situación                                                  | Resultado        |
|------|------------------------------------------------------------|------------------|
| N2   | En juego, terminada, y una reabierta que tiene en su papelera | Solo la primera |
| N2   | Más en juego que el tope                                    | Hasta el tope    |
"""

from datetime import timedelta

import pytest

from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.quick_match.infrastructure.persistence.sqlalchemy.quick_match_repository import (
    SQLAlchemyQuickMatchRepository,
)
from tests.integration.modules.competition.infrastructure.persistence.sqlalchemy.test_envelope_repository import (  # noqa: F401
    jugadores,
)
from tests.integration.modules.social.infrastructure.test_shared_games_repositories import (  # noqa: F401
    _rapida,
    campo,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

EN_JUEGO = QuickMatchStatus.IN_PROGRESS


async def test_n2_only_the_ones_in_play_and_not_in_the_trash(db_session, jugadores, campo):  # noqa: F811
    yo, otro = jugadores[0], jugadores[1]
    en_juego = await _rapida(db_session, campo, otro, [yo], terminar=False)
    await _rapida(db_session, campo, otro, [yo])
    tirada = await _rapida(db_session, campo, otro, [yo], oculta_por=yo)
    tirada.reopen(tirada.finished_at + timedelta(hours=1))
    repo = SQLAlchemyQuickMatchRepository(db_session)
    await repo.update(tirada)
    await db_session.commit()

    ids = await repo.list_ids_for_user(yo, EN_JUEGO, 10)

    assert ids == [en_juego.id]
    # Para el otro jugador la reabierta sí está en juego
    assert set(await repo.list_ids_for_user(otro, EN_JUEGO, 10)) == {en_juego.id, tirada.id}


async def test_n2_the_limit_is_respected(db_session, jugadores, campo):  # noqa: F811
    yo, otro = jugadores[0], jugadores[1]
    for _ in range(3):
        await _rapida(db_session, campo, yo, [otro], terminar=False)

    ids = await SQLAlchemyQuickMatchRepository(db_session).list_ids_for_user(yo, EN_JUEGO, 2)

    assert len(ids) == 2
