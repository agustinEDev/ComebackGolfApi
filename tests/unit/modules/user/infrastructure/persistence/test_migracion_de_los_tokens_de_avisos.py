"""
La migración c4f8a2d6e1b9 (ADR-063): la tabla `push_tokens`. Aditiva; cuelga del head
anterior y es el único head. Los mappers la conocen con su cascada desde el dispositivo.
"""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

from alembic.config import Config
from alembic.script import ScriptDirectory

from src.config.mappers import start_all_mappers
from src.shared.infrastructure.persistence.sqlalchemy.base import metadata

RAIZ = Path(__file__).resolve().parents[6]
REVISION = "c4f8a2d6e1b9"


def _migracion():
    fichero = next((RAIZ / "alembic" / "versions").glob(f"{REVISION}_*.py"))
    spec = importlib.util.spec_from_file_location("migracion_de_los_tokens", fichero)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_migration_hangs_from_previous_head_and_is_the_only_head():
    """Given las migraciones / Then va tras b8e4f2a6c9d1 y el único head pasa por ella."""
    scripts = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))

    assert scripts.get_revision(REVISION).down_revision == "b8e4f2a6c9d1"
    heads = scripts.get_heads()
    assert len(heads) == 1
    assert REVISION in {r.revision for r in scripts.iterate_revisions(heads[0], "base")}


def test_migration_creates_only_the_new_table_and_drops_it_on_downgrade(monkeypatch):
    """
    Given: La migración
    When: Sube y baja
    Then: Crea solo `push_tokens` (nada que toque lo que ya existe), con tope de bloqueo,
          y al bajar la borra
    """
    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)

    migracion.upgrade()
    migracion.downgrade()

    assert [c.args[0] for c in op.create_table.call_args_list] == ["push_tokens"]
    assert not op.add_column.called and not op.alter_column.called
    assert "lock_timeout" in op.execute.call_args.args[0]
    assert [c.args[0] for c in op.drop_table.call_args_list] == ["push_tokens"]


def test_the_mappers_know_the_table_with_its_cascade():
    """
    Given: Los mappers
    When: Se arrancan
    Then: `push_tokens` está, con la clave ajena al dispositivo en cascada y el token único
    """
    start_all_mappers()

    tabla = metadata.tables["push_tokens"]
    (clave,) = tabla.c.device_id.foreign_keys
    assert clave.column.table.name == "user_devices"
    assert clave.ondelete == "CASCADE"
    assert tabla.c.token.unique is True
    assert tabla.c.token.type.length == 1024


def test_migration_and_mapper_share_the_same_check_constraints(monkeypatch):
    """
    Given: La migración y el mapper (los tests construyen el esquema con el mapper)
    When: Se comparan sus restricciones CHECK
    Then: Son las mismas, también la que exige el entorno de APNs en iOS (un NULL la
          dejaba pasar)
    """
    from sqlalchemy import CheckConstraint

    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)
    migracion.upgrade()
    start_all_mappers()

    de_la_migracion = {
        c.name: str(c.sqltext)
        for c in op.create_table.call_args.args
        if isinstance(c, CheckConstraint)
    }
    del_mapper = {
        c.name: str(c.sqltext)
        for c in metadata.tables["push_tokens"].constraints
        if isinstance(c, CheckConstraint)
    }
    assert de_la_migracion == del_mapper
    assert "apns_environment IS NOT NULL" in de_la_migracion["ck_push_tokens_apns_environment"]
