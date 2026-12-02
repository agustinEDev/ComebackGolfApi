"""
`lock_for_pairing` del repositorio de usuarios (1 y 2 dic 2026, ADR-059).

Generar o reasignar un partido bloquea (FOR KEY SHARE) las cuentas de sus jugadores en
su transacción, y el borrado de una cuenta bloquea la suya con FOR UPDATE: uno espera al
otro (la tabla de conflictos de bloqueos de fila de Postgres). Aquí se prueba qué devuelve
y que el bloqueo se toma; la espera entre dos sesiones la garantiza Postgres.
"""

import pytest
from sqlalchemy import text

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.sqlalchemy.user_repository import (
    SQLAlchemyUserRepository,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.integration


async def _cuenta(db_session, email: str) -> User:
    user = User.create(
        first_name="Ana", last_name="Garcia", email_str=email, plain_password="ValidPassword123!"
    )
    await SQLAlchemyUserRepository(db_session).save(user)
    await db_session.commit()
    return user


async def test_bloquear_para_emparejar_devuelve_solo_las_activas_sin_anonimizar(db_session):
    """
    Given: una cuenta activa, una desactivada por el administrador, una anonimizada (al
           borrarla) y un id que no existe
    When: se bloquean para emparejar
    Then: solo vuelve la activa: una inactiva no vuelve a emparejarse (2 dic 2026)
    """
    activa = await _cuenta(db_session, "par-1@example.com")
    desactivada = await _cuenta(db_session, "par-2@example.com")
    anonimizada = await _cuenta(db_session, "par-4@example.com")
    await db_session.execute(
        text("UPDATE users SET is_active = false WHERE id = :id"), {"id": str(desactivada.id)}
    )
    anonimizada.anonimiza(ahora_utc_sin_zona())
    await SQLAlchemyUserRepository(db_session).save(anonimizada)
    await db_session.commit()
    no_existe = UserId.generate()

    repo = SQLAlchemyUserRepository(db_session)
    se_pueden = await repo.lock_for_pairing([activa.id, desactivada.id, anonimizada.id, no_existe])

    assert se_pueden == {activa.id}
    await db_session.rollback()


async def test_bloquear_para_emparejar_con_una_cuenta_toma_un_bloqueo_de_fila(db_session):
    """
    Given: una cuenta
    When: se bloquea para emparejar
    Then: la transacción tiene ya un id propio (FOR KEY SHARE marca la fila con él) hasta
          que acaba
    """
    cuenta = await _cuenta(db_session, "par-3@example.com")
    repo = SQLAlchemyUserRepository(db_session)

    await repo.lock_for_pairing([cuenta.id])

    bloqueos = await db_session.execute(
        text(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'transactionid' "
            "AND pid = pg_backend_pid()"
        )
    )
    assert bloqueos.scalar_one() >= 1
    await db_session.rollback()


async def test_bloquear_para_emparejar_sin_cuentas_no_consulta_nada(db_session):
    """Given: ninguna cuenta / When: se bloquea para emparejar / Then: conjunto vacío."""
    assert await SQLAlchemyUserRepository(db_session).lock_for_pairing([]) == set()
