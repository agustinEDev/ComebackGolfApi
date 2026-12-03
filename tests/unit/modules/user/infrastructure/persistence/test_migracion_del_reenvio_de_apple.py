"""
La migración b8e4f2a6c9d1 (ADR-062): `user_oauth_accounts.email_relay_disabled_at`, para
los avisos email-disabled/enabled de Apple. Aditiva: NULL-able sin valor por defecto; cuelga
del head de Apple y es el único head. El mapper la conoce.
"""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

from alembic.config import Config
from alembic.script import ScriptDirectory

from src.config.mappers import start_all_mappers
from src.shared.infrastructure.persistence.sqlalchemy.base import metadata

RAIZ = Path(__file__).resolve().parents[6]
REVISION = "b8e4f2a6c9d1"


def _migracion():
    fichero = next((RAIZ / "alembic" / "versions").glob(f"{REVISION}_*.py"))
    spec = importlib.util.spec_from_file_location("migracion_del_reenvio", fichero)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_migration_hangs_from_the_revocation_subject_one_and_is_the_only_head():
    """Given las migraciones / Then va tras a7d3e9f1c5b2 y es el único head."""
    scripts = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))

    assert scripts.get_revision(REVISION).down_revision == "a7d3e9f1c5b2"
    assert scripts.get_heads() == [REVISION]


def test_migration_adds_one_nullable_column_and_drops_it(monkeypatch):
    """
    Given: La migración
    When: Sube y baja
    Then: Una columna NULL-able sin valor por defecto, con tope de bloqueo; y la misma al bajar
    """
    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)

    migracion.upgrade()
    migracion.downgrade()

    ((tabla, columna),) = [c.args for c in op.add_column.call_args_list]
    assert (tabla, columna.name) == ("user_oauth_accounts", "email_relay_disabled_at")
    assert columna.nullable is True and columna.server_default is None
    assert "lock_timeout" in op.execute.call_args.args[0]
    assert [c.args for c in op.drop_column.call_args_list] == [
        ("user_oauth_accounts", "email_relay_disabled_at")
    ]


def test_the_mapper_knows_the_column():
    """Given los mappers / Then la tabla de vínculos tiene la columna, NULL-able."""
    start_all_mappers()

    columna = metadata.tables["user_oauth_accounts"].c.email_relay_disabled_at
    assert columna.nullable is True
