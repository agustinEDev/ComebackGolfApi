"""
La migración a7d3e9f1c5b2 (ADR-060): el `sub` de Apple en la cola de revocaciones, para no
revocar el token de un Apple que se ha vuelto a vincular. Aditiva y el único head.
"""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

from alembic.config import Config
from alembic.script import ScriptDirectory

RAIZ = Path(__file__).resolve().parents[6]
REVISION = "a7d3e9f1c5b2"


def _migracion():
    fichero = next((RAIZ / "alembic" / "versions").glob(f"{REVISION}_*.py"))
    spec = importlib.util.spec_from_file_location("migracion_del_sub", fichero)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_migration_hangs_from_the_retry_one_and_stays_in_the_only_chain():
    """Given las migraciones / Then va tras f6c2a8d4b1e3, en la única cadena."""
    scripts = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))

    assert scripts.get_revision(REVISION).down_revision == "f6c2a8d4b1e3"
    heads = scripts.get_heads()
    # Ya no es el head (los avisos de Apple, b8e4f2a6c9d1, cuelgan de ella), pero sigue en
    # la única cadena
    assert len(heads) == 1
    assert REVISION in {r.revision for r in scripts.iterate_revisions(heads[0], "base")}


def test_migration_adds_one_nullable_column_and_drops_it(monkeypatch):
    """
    Given: La migración
    When: Sube y baja
    Then: Una columna NULL-able sin valor por defecto, y la misma al bajar
    """
    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)

    migracion.upgrade()
    migracion.downgrade()

    ((tabla, columna),) = [ll.args for ll in op.add_column.call_args_list]
    assert (tabla, columna.name) == ("apple_revocations_pending", "provider_user_id")
    assert columna.nullable is True and columna.server_default is None
    assert [ll.args for ll in op.drop_column.call_args_list] == [
        ("apple_revocations_pending", "provider_user_id")
    ]
