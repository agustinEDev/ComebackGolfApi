"""
La migración a9c3e5f7b2d4 (ADR-064): `language` y `time_zone` en `users`. Aditiva (dos
columnas que admiten NULL, sin valor por defecto); cuelga del head anterior y es el único
head. Los mappers conocen las dos columnas con el mismo tipo.
"""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

from alembic.config import Config
from alembic.script import ScriptDirectory

from src.config.mappers import start_all_mappers
from src.shared.infrastructure.persistence.sqlalchemy.base import metadata

RAIZ = Path(__file__).resolve().parents[6]
REVISION = "a9c3e5f7b2d4"


def _migracion():
    fichero = next((RAIZ / "alembic" / "versions").glob(f"{REVISION}_*.py"))
    spec = importlib.util.spec_from_file_location("migracion_de_las_preferencias", fichero)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_migration_hangs_from_previous_head_and_is_the_only_head():
    """Given las migraciones / Then va tras e7b1c3d5f9a2 y el único head pasa por ella."""
    scripts = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))

    assert scripts.get_revision(REVISION).down_revision == "e7b1c3d5f9a2"
    heads = scripts.get_heads()
    assert len(heads) == 1
    assert REVISION in {r.revision for r in scripts.iterate_revisions(heads[0], "base")}


def test_migration_adds_two_nullable_columns_and_drops_them_on_downgrade(monkeypatch):
    """
    Given: La migración
    When: Sube y baja
    Then: Añade a `users` solo `language` (2) y `time_zone` (64), las dos con NULL y sin
          valor por defecto, con tope de bloqueo; al bajar, las quita
    """
    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)

    migracion.upgrade()
    migracion.downgrade()

    columnas = [(c.args[0], c.args[1]) for c in op.add_column.call_args_list]
    assert [(t, c.name, c.type.length, c.nullable) for t, c in columnas] == [
        ("users", "language", 2, True),
        ("users", "time_zone", 64, True),
    ]
    assert all(c.server_default is None for _, c in columnas)
    assert not op.create_table.called and not op.alter_column.called
    assert "lock_timeout" in op.execute.call_args.args[0]
    assert [c.args for c in op.drop_column.call_args_list] == [
        ("users", "time_zone"),
        ("users", "language"),
    ]


def test_the_mappers_know_both_columns_with_the_same_length():
    """Given los mappers / Then `users` tiene las dos columnas, con NULL y el mismo largo."""
    start_all_mappers()
    tabla = metadata.tables["users"]

    assert tabla.c.language.nullable and tabla.c.time_zone.nullable
    assert tabla.c.language.type.impl.length == 2
    assert tabla.c.time_zone.type.impl.length == 64
