"""
Dónde se guarda lo de Apple (ADR-060): las tres columnas nuevas de
`user_oauth_accounts`, la tabla `apple_revocations_pending`, su repositorio en memoria y
la migración que las crea (que cuelga del head anterior, sube y baja).
"""

import importlib.util
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory

from src.config.mappers import start_all_mappers
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.infrastructure.persistence.in_memory.in_memory_revocacion_pendiente_repository import (
    InMemoryRevocacionPendienteRepository,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.infrastructure.persistence.sqlalchemy.base import metadata

RAIZ = Path(__file__).resolve().parents[6]
REVISION = "e3a9c7b5d1f2"
COLUMNAS_NUEVAS = ("refresh_token_cifrado", "client_id", "is_private_email")


def _migracion():
    fichero = next((RAIZ / "alembic" / "versions").glob(f"{REVISION}_*.py"))
    spec = importlib.util.spec_from_file_location("migracion_de_apple", fichero)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_mappers_with_apple_know_the_new_columns_as_nullable():
    """
    Given: Todos los mappers arrancados
    When: Se mira `user_oauth_accounts`
    Then: Tiene las tres columnas de Apple, NULL-ables (las filas de Google no las llevan)
    """
    start_all_mappers()
    tabla = metadata.tables["user_oauth_accounts"]

    for nombre in COLUMNAS_NUEVAS:
        assert tabla.c[nombre].nullable is True, nombre


def test_mappers_with_apple_know_the_revocation_queue_without_users_fk():
    """
    Given: Todos los mappers arrancados
    When: Se mira `apple_revocations_pending`
    Then: Existe con sus columnas, y sin clave ajena a `users` (sobrevive a la cuenta)
    """
    start_all_mappers()
    tabla = metadata.tables["apple_revocations_pending"]

    assert set(tabla.c.keys()) == {
        "id",
        "token_cifrado",
        "client_id",
        "attempts",
        "last_error_at",
        "created_at",
        # El reintento con esperas (PR 7a, migración f6c2a8d4b1e3)
        "next_attempt_at",
        # El sub de Apple del token (migración a7d3e9f1c5b2)
        "provider_user_id",
    }
    assert not tabla.foreign_keys
    assert tabla.c.last_error_at.nullable is True
    assert tabla.c.token_cifrado.nullable is False


def test_migration_hangs_from_the_previous_head_and_is_the_only_head():
    """
    Given: Las migraciones
    When: Se mira la de Apple
    Then: Va tras d9f3b7a5c2e1 y la cadena tiene un solo head
    """
    scripts = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))

    assert scripts.get_revision(REVISION).down_revision == "d9f3b7a5c2e1"
    heads = scripts.get_heads()
    assert len(heads) == 1
    assert REVISION in {r.revision for r in scripts.iterate_revisions(heads[0], "base")}


def test_migration_upgrade_adds_nullable_columns_without_default(monkeypatch):
    """
    Given: La migración
    When: Sube
    Then: Tres columnas NULL-ables sin valor por defecto (solo catálogo: la release
          anterior sigue funcionando) y la tabla de la cola
    """
    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)

    migracion.upgrade()

    anadidas = {}
    for llamada in op.add_column.call_args_list:
        tabla, columna = llamada.args
        assert tabla == "user_oauth_accounts"
        anadidas[columna.name] = columna
    assert set(anadidas) == set(COLUMNAS_NUEVAS)
    for columna in anadidas.values():
        assert columna.nullable is True
        assert columna.server_default is None
    assert isinstance(anadidas["is_private_email"].type, sa.Boolean)
    assert op.create_table.call_args.args[0] == "apple_revocations_pending"


def test_migration_downgrade_drops_what_upgrade_added(monkeypatch):
    """
    Given: La migración
    When: Baja
    Then: Quita la tabla y las tres columnas
    """
    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)

    migracion.downgrade()

    op.drop_table.assert_called_once_with("apple_revocations_pending")
    quitadas = {llamada.args[1] for llamada in op.drop_column.call_args_list}
    assert quitadas == set(COLUMNAS_NUEVAS)


@pytest.mark.asyncio
async def test_in_memory_queue_with_two_returns_due_oldest_first_and_deletes():
    """
    Given: Dos revocaciones encoladas y ya vencidas, la más nueva primero
    When: Se piden las que tocan y se borra una
    Then: Salen por antigüedad, el límite se respeta y la borrada ya no está
    """
    repo = InMemoryRevocacionPendienteRepository()
    vieja = RevocacionPendiente.encola("k.a", "c.d", ahora=datetime(2026, 12, 1))
    nueva = RevocacionPendiente.encola("k.b", "c.d", ahora=datetime(2026, 12, 2))
    await repo.save(nueva)
    await repo.save(vieja)
    ahora = datetime(2026, 12, 3)

    assert await repo.find_vencidas(ahora, 10) == [vieja, nueva]
    assert await repo.find_vencidas(ahora, 1) == [vieja]
    await repo.delete(vieja)
    assert await repo.find_vencidas(ahora, 10) == [nueva]


def test_in_memory_uow_has_the_apple_revocation_queue():
    """
    Given: El UoW en memoria
    When: Se pide la cola de Apple
    Then: Es el repositorio en memoria
    """
    assert isinstance(InMemoryUnitOfWork().apple_revocations, InMemoryRevocacionPendienteRepository)


@pytest.mark.asyncio
async def test_sqlalchemy_queue_find_vencidas_has_the_domain_rule_and_skips_locked():
    """
    Given: El repositorio de SQLAlchemy de la cola
    When: Se piden las que tocan
    Then: La consulta es la regla del dominio (`toca`: sin agotar y pasada su espera) y
          bloquea sus filas saltando las ya bloqueadas, por antigüedad y con límite
    """
    from unittest.mock import AsyncMock

    from sqlalchemy.dialects import postgresql

    from src.modules.user.domain.entities.revocacion_pendiente import MAXIMO_DE_INTENTOS
    from src.modules.user.infrastructure.persistence.sqlalchemy.revocacion_pendiente_repository import (
        SQLAlchemyRevocacionPendienteRepository,
    )

    start_all_mappers()
    sesion = MagicMock()
    sesion.execute = AsyncMock(return_value=MagicMock())
    repo = SQLAlchemyRevocacionPendienteRepository(sesion)

    await repo.find_vencidas(datetime(2026, 12, 3), 5)

    consulta = sesion.execute.await_args.args[0].compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    sql = " ".join(str(consulta).split())
    assert f"apple_revocations_pending.attempts < {MAXIMO_DE_INTENTOS}" in sql
    assert (
        "(apple_revocations_pending.next_attempt_at IS NULL OR "
        "apple_revocations_pending.next_attempt_at <= '2026-12-03 00:00:00')"
    ) in sql
    assert "FOR UPDATE SKIP LOCKED" in sql
    assert "ORDER BY apple_revocations_pending.created_at" in sql
    assert "LIMIT 5" in sql
