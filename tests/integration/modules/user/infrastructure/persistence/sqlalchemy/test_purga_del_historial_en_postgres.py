"""
La purga del historial de contraseñas contra PostgreSQL (auditoría v2, DB-F06).

Un solo DELETE con la subconsulta de las que se quedan: las de esa cuenta anteriores al
corte se borran, salvo las más recientes que aún mira el cambio de seguridad.

| Caso | Historial                                   | Corte    | Se quedan | Se borran |
|------|---------------------------------------------|----------|-----------|-----------|
| G1   | 4 recientes y 3 de hace dos años            | un año   | 5         | 2         |
| G2   | 7 de hace dos años                          | un año   | 5         | 2         |
| G3   | 7 de hace dos años de OTRA cuenta           | un año   | 7 (otra)  | 0         |
"""

from datetime import timedelta

import pytest

from src.modules.user.domain.entities.password_history import PasswordHistory
from src.modules.user.domain.entities.user import User
from src.modules.user.infrastructure.persistence.sqlalchemy.password_history_repository import (
    SQLAlchemyPasswordHistoryRepository,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.user_repository import (
    SQLAlchemyUserRepository,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.integration

UN_ANO = timedelta(days=365)
DOS_ANOS = timedelta(days=730)


async def _cuenta(db_session, email: str) -> User:
    user = User.create(
        first_name="Ana", last_name="Lopez", email_str=email, plain_password="ValidPassword123!"
    )
    await SQLAlchemyUserRepository(db_session).save(user)
    await db_session.commit()
    return user


async def _historial(repo, user: User, cuantas: int, hace: timedelta) -> None:
    ahora = ahora_utc_sin_zona()
    for i in range(cuantas):
        await repo.save(
            PasswordHistory(
                id=None,
                user_id=user.id,
                password_hash=f"hash-{hace.days}-{i}",
                created_at=ahora - hace - timedelta(minutes=i),
            )
        )


async def test_g1_borra_las_de_mas_de_un_ano(db_session):
    repo = SQLAlchemyPasswordHistoryRepository(db_session)
    user = await _cuenta(db_session, "g1@example.com")
    await _historial(repo, user, 4, timedelta(days=1))
    await _historial(repo, user, 3, DOS_ANOS)

    borradas = await repo.purge_older_than(
        user.id, before=ahora_utc_sin_zona() - UN_ANO, keep_recent=5
    )
    await db_session.commit()

    quedan = await repo.find_recent_by_user(user.id, limit=100)
    assert borradas == 2
    assert len(quedan) == 5


async def test_g2_las_5_mas_recientes_se_quedan_aunque_sean_viejas(db_session):
    repo = SQLAlchemyPasswordHistoryRepository(db_session)
    user = await _cuenta(db_session, "g2@example.com")
    await _historial(repo, user, 7, DOS_ANOS)

    borradas = await repo.purge_older_than(
        user.id, before=ahora_utc_sin_zona() - UN_ANO, keep_recent=5
    )
    await db_session.commit()

    quedan = {h.password_hash for h in await repo.find_recent_by_user(user.id, limit=100)}
    assert borradas == 2
    assert quedan == {f"hash-730-{i}" for i in range(5)}


async def test_g3_no_toca_otra_cuenta(db_session):
    repo = SQLAlchemyPasswordHistoryRepository(db_session)
    user = await _cuenta(db_session, "g3@example.com")
    otra = await _cuenta(db_session, "g3-otra@example.com")
    await _historial(repo, otra, 7, DOS_ANOS)

    borradas = await repo.purge_older_than(
        user.id, before=ahora_utc_sin_zona() - UN_ANO, keep_recent=5
    )
    await db_session.commit()

    assert borradas == 0
    assert len(await repo.find_recent_by_user(otra.id, limit=100)) == 7
