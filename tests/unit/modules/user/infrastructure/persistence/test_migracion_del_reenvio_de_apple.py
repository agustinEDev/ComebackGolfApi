"""
La migración b8e4f2a6c9d1 (ADR-061 y ADR-062): el reenvío de Apple en el vínculo, el código
para reautenticarse en su casilla y el borrado pendiente de Apple. Aditiva; cuelga del head
de Apple y es el único head. Los mappers la conocen.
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
    """Given las migraciones / Then va tras a7d3e9f1c5b2 y el único head pasa por ella."""
    scripts = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))

    assert scripts.get_revision(REVISION).down_revision == "a7d3e9f1c5b2"
    heads = scripts.get_heads()
    assert len(heads) == 1
    assert REVISION in {r.revision for r in scripts.iterate_revisions(heads[0], "base")}


ESPERADAS = {
    ("user_oauth_accounts", "email_relay_disabled_at"),
    ("user_oauth_accounts", "email_relay_event_at"),
    ("users", "reauth_code_hash"),
    ("users", "reauth_code_expires_at"),
    ("users", "reauth_code_attempts"),
    ("users", "apple_deletion_requested_at"),
}


def test_migration_adds_the_six_columns_without_breaking_the_previous_release(monkeypatch):
    """
    Given: La migración
    When: Sube y baja
    Then: Las seis columnas, NULL-ables y sin valor por defecto salvo los fallos del código
          (NOT NULL con 0, que la release anterior no escribe), con tope de bloqueo; y las
          mismas al bajar
    """
    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)

    migracion.upgrade()
    migracion.downgrade()

    anadidas = {(c.args[0], c.args[1].name): c.args[1] for c in op.add_column.call_args_list}
    assert set(anadidas) == ESPERADAS
    intentos = anadidas.pop(("users", "reauth_code_attempts"))
    assert intentos.nullable is False and intentos.server_default.arg == "0"
    assert all(c.nullable is True and c.server_default is None for c in anadidas.values())
    assert "lock_timeout" in op.execute.call_args.args[0]
    assert {c.args for c in op.drop_column.call_args_list} == ESPERADAS


def test_the_mappers_know_the_columns():
    """Given los mappers / Then las seis columnas están en sus tablas."""
    start_all_mappers()

    for tabla, columna in ESPERADAS:
        assert columna in metadata.tables[tabla].c, (tabla, columna)
