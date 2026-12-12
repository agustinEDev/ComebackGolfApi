"""
El recuento de novedades sin los avisos propios de lo que ya cuenta como pendiente
(ADR-063, el número del icono), en Postgres y en memoria: la misma regla.

| Caso | Aviso                                           | Se cuenta |
|------|-------------------------------------------------|-----------|
| A1   | mío, del tipo y origen pedidos                  | no        |
| A2   | mío, del mismo origen pero de otro tipo         | sí        |
| A3   | mío, del mismo tipo pero de otro origen         | sí        |
| A4   | de otro, del tipo y origen pedidos              | sí        |
| A5   | mío, de un tipo pedido sin origen (`types`)     | no        |
| A6   | mío, en silencio (`silent`)                      | no        |
"""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from src.modules.social.domain.entities.activity_event import ActivityEvent
from src.modules.social.domain.repositories.activity_event_repository_interface import (
    ActivitySlice,
    OwnNotices,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.social.infrastructure.persistence.in_memory.in_memory_activity_event_repository import (
    InMemoryActivityEventRepository,
)
from src.modules.social.infrastructure.persistence.sqlalchemy.activity_event_repository import (
    SQLAlchemyActivityEventRepository,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.infrastructure.persistence.sqlalchemy.user_repository import (
    SQLAlchemyUserRepository,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

VISITA = datetime(2026, 12, 1, 12, 0)
PLAZA = ActivityEventType.PLACE_FROM_WAITING_LIST
NO_ENCONTRADO = ActivityEventType.RFEG_HANDICAP_NOT_FOUND
TIPOS = frozenset({PLAZA, NO_ENCONTRADO})


async def _user(db_session) -> User:
    user = User.create(
        first_name="Ana",
        last_name="Garcia",
        email_str=f"own-{uuid4().hex[:8]}@example.com",
        plain_password="ValidPassword123!",
    )
    await SQLAlchemyUserRepository(db_session).save(user)
    await db_session.commit()
    return user


def _aviso(
    user: User, tipo: ActivityEventType, origen: str, i: int, silent: bool = False
) -> ActivityEvent:
    return ActivityEvent.create(
        user_id=user.id,
        type=tipo,
        occurred_at=VISITA,
        source_match_id=origen,
        payload={"silent": True} if silent else {},
        published_at=VISITA + timedelta(minutes=i + 1),
    )


@pytest.mark.parametrize("en_memoria", [False, True])
async def test_count_in_skips_only_own_notices_of_pending_items(db_session, en_memoria):
    """
    A1-A4. Given mis avisos (plaza de la franja 1, plaza de la franja 2, RFEG de la
           franja 1) y el aviso de otro de la plaza de la franja 1
    When: Se cuentan sin mis avisos de la plaza de la franja 1
    Then: 3: todos menos ese
    """
    yo, otro = await _user(db_session), await _user(db_session)
    eventos = [
        _aviso(yo, PLAZA, "franja-1", 0),
        _aviso(yo, NO_ENCONTRADO, "franja-1", 1),
        _aviso(yo, PLAZA, "franja-2", 2),
        _aviso(otro, PLAZA, "franja-1", 3),
    ]
    if en_memoria:
        repository = InMemoryActivityEventRepository()
    else:
        repository = SQLAlchemyActivityEventRepository(db_session)
    await repository.add_many(eventos)
    await db_session.commit()

    cuenta = await repository.count_in(
        [ActivitySlice(user_ids=(yo.id, otro.id), types=TIPOS)],
        since=VISITA,
        skip_own_notices=OwnNotices(yo.id, frozenset({(PLAZA, "franja-1")})),
    )

    assert cuenta == 3


@pytest.mark.parametrize("en_memoria", [False, True])
async def test_count_in_skips_own_notices_of_a_type_whatever_their_source(db_session, en_memoria):
    """
    A5. Given mis avisos (plaza de dos franjas, RFEG) y el aviso de plaza de otro
    When: Se cuentan sin mis avisos de plaza, sea cual sea su origen (`types`, ADR-066)
    Then: 2: mi RFEG y el de otro
    """
    yo, otro = await _user(db_session), await _user(db_session)
    eventos = [
        _aviso(yo, PLAZA, "franja-1", 0),
        _aviso(yo, PLAZA, "franja-2", 1),
        _aviso(yo, NO_ENCONTRADO, "franja-1", 2),
        _aviso(otro, PLAZA, "franja-1", 3),
    ]
    if en_memoria:
        repository = InMemoryActivityEventRepository()
    else:
        repository = SQLAlchemyActivityEventRepository(db_session)
    await repository.add_many(eventos)
    await db_session.commit()

    cuenta = await repository.count_in(
        [ActivitySlice(user_ids=(yo.id, otro.id), types=TIPOS)],
        since=VISITA,
        skip_own_notices=OwnNotices(yo.id, frozenset(), frozenset({PLAZA})),
    )

    assert cuenta == 2


@pytest.mark.parametrize("en_memoria", [False, True])
async def test_count_in_skips_own_silent_notices(db_session, en_memoria):
    """
    A6. Given un aviso mío marcado en silencio (`silent`, ADR-066), otro mío normal y uno
        en silencio de otro
    When: Se cuentan sin mis avisos en silencio
    Then: 2: el mío normal y el del otro
    """
    yo, otro = await _user(db_session), await _user(db_session)
    silencioso = _aviso(yo, PLAZA, "franja-1", 0, silent=True)
    silencioso_de_otro = _aviso(otro, PLAZA, "franja-1", 2, silent=True)
    eventos = [silencioso, _aviso(yo, NO_ENCONTRADO, "franja-1", 1), silencioso_de_otro]
    if en_memoria:
        repository = InMemoryActivityEventRepository()
    else:
        repository = SQLAlchemyActivityEventRepository(db_session)
    await repository.add_many(eventos)
    await db_session.commit()

    cuenta = await repository.count_in(
        [ActivitySlice(user_ids=(yo.id, otro.id), types=TIPOS)],
        since=VISITA,
        skip_own_notices=OwnNotices(yo.id, frozenset(), frozenset(), silent=True),
    )

    assert cuenta == 2
