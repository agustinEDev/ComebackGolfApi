"""
La migración e7b1c3d5f9a2 (ADR-063, parte 2): la tabla `push_outbox`. Aditiva; cuelga
del head anterior y es el único head. Los mappers la conocen con su cascada desde la
cuenta y las mismas restricciones e índices.
"""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint

from src.config.mappers import start_all_mappers
from src.shared.infrastructure.persistence.sqlalchemy.base import metadata

RAIZ = Path(__file__).resolve().parents[6]
REVISION = "e7b1c3d5f9a2"


def _migracion():
    fichero = next((RAIZ / "alembic" / "versions").glob(f"{REVISION}_*.py"))
    spec = importlib.util.spec_from_file_location("migracion_de_la_cola", fichero)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _sube(monkeypatch):
    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)
    migracion.upgrade()
    return migracion, op


def test_migration_hangs_from_previous_head_and_is_the_only_head():
    """Given las migraciones / Then va tras d5a9b3e7f2c4 y es el único head."""
    scripts = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))

    assert scripts.get_revision(REVISION).down_revision == "d5a9b3e7f2c4"
    heads = scripts.get_heads()
    assert len(heads) == 1
    assert REVISION in {r.revision for r in scripts.iterate_revisions(heads[0], "base")}
    _ = [REVISION]


def test_migration_creates_only_the_new_table_and_drops_it_on_downgrade(monkeypatch):
    """
    Given: La migración
    When: Sube y baja
    Then: Crea solo `push_outbox` y sus índices y añade a `push_tokens` solo `last_badge`
          (que admite NULL: aditiva), con tope de bloqueo; al bajar, quita las dos cosas
    """
    migracion, op = _sube(monkeypatch)
    migracion.downgrade()

    assert [c.args[0] for c in op.create_table.call_args_list] == ["push_outbox"]
    ((tabla, columna),) = [c.args for c in op.add_column.call_args_list]
    assert (tabla, columna.name, columna.nullable) == ("push_tokens", "last_badge", True)
    assert not op.alter_column.called
    assert "lock_timeout" in op.execute.call_args.args[0]
    assert [c.args[0] for c in op.drop_table.call_args_list] == ["push_outbox"]
    assert [c.args for c in op.drop_column.call_args_list] == [("push_tokens", "last_badge")]


def test_migration_and_mapper_share_constraints_and_indexes(monkeypatch):
    """
    Given: La migración y el mapper (los tests construyen el esquema con el mapper)
    When: Se comparan sus restricciones CHECK, sus índices y la clave ajena
    Then: Son los mismos, con la cascada desde la cuenta
    """
    _, op = _sube(monkeypatch)
    start_all_mappers()
    tabla = metadata.tables["push_outbox"]

    de_la_migracion = {
        c.name: str(c.sqltext)
        for c in op.create_table.call_args.args
        if isinstance(c, CheckConstraint)
    }
    del_mapper = {
        c.name: str(c.sqltext) for c in tabla.constraints if isinstance(c, CheckConstraint)
    }
    assert de_la_migracion == del_mapper
    indices_migracion = {
        c.args[0]: (c.args[2], str(c.kwargs.get("postgresql_where")))
        for c in op.create_index.call_args_list
    }
    indices_mapper = {
        i.name: ([col.name for col in i.columns], str(i.dialect_options["postgresql"]["where"]))
        for i in tabla.indexes
    }
    assert indices_migracion == indices_mapper
    (clave,) = tabla.c.user_id.foreign_keys
    assert (clave.column.table.name, clave.ondelete) == ("users", "CASCADE")
