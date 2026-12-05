"""
Las migraciones f8c2d4e6a1b3 y b6d8f0a2c4e7 (ADR-063): las tablas `round_opening_notices` e
`invitation_expiry_notices`. Aditivas; la primera cuelga de la del idioma y la zona horaria
(ADR-064) y la segunda de ella, que es el único head. Los mappers las conocen con su clave
compuesta y su cascada.
"""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

from alembic.config import Config
from alembic.script import ScriptDirectory

from src.config.mappers import start_all_mappers
from src.shared.infrastructure.persistence.sqlalchemy.base import metadata

RAIZ = Path(__file__).resolve().parents[6]
REVISION = "f8c2d4e6a1b3"


def _migracion(revision: str = REVISION):
    fichero = next((RAIZ / "alembic" / "versions").glob(f"{revision}_*.py"))
    spec = importlib.util.spec_from_file_location("migracion_de_las_aperturas", fichero)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_migration_hangs_from_the_preferences_and_is_in_the_only_head():
    """Given las migraciones / Then va tras a9c3e5f7b2d4 y el único head pasa por ella."""
    scripts = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))

    assert scripts.get_revision(REVISION).down_revision == "a9c3e5f7b2d4"
    heads = scripts.get_heads()
    assert len(heads) == 1
    assert REVISION in {r.revision for r in scripts.iterate_revisions(heads[0], "base")}


def test_migration_creates_only_its_table_and_drops_it_on_downgrade(monkeypatch):
    """
    Given: La migración
    When: Sube y baja
    Then: Crea solo `round_opening_notices`, con tope de bloqueo; al bajar la borra
    """
    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)

    migracion.upgrade()
    migracion.downgrade()

    assert [c.args[0] for c in op.create_table.call_args_list] == ["round_opening_notices"]
    assert not op.add_column.called and not op.alter_column.called
    assert "lock_timeout" in op.execute.call_args.args[0]
    assert [c.args[0] for c in op.drop_table.call_args_list] == ["round_opening_notices"]


def test_the_mapper_knows_the_composite_key_and_the_cascade():
    """Given los mappers / Then clave (ronda, apertura) y cascada desde `rounds`."""
    start_all_mappers()
    tabla = metadata.tables["round_opening_notices"]

    assert [c.name for c in tabla.primary_key.columns] == ["round_id", "opens_at"]
    (clave,) = tabla.c.round_id.foreign_keys
    assert (clave.column.table.name, clave.ondelete) == ("rounds", "CASCADE")


REVISION_DE_LAS_CADUCADAS = "b6d8f0a2c4e7"


def test_expiry_migration_hangs_from_the_openings_and_is_in_the_line_of_the_head():
    """Given las migraciones / Then la de las caducadas va tras la de las aperturas, en la línea
    del único head (después vino d7f9b1c3e5a8)."""
    scripts = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))

    assert scripts.get_revision(REVISION_DE_LAS_CADUCADAS).down_revision == REVISION
    (head,) = scripts.get_heads()
    assert REVISION_DE_LAS_CADUCADAS in {
        r.revision for r in scripts.iterate_revisions(head, "base")
    }


def test_expiry_migration_creates_only_its_table_and_drops_it_on_downgrade(monkeypatch):
    """
    Given: La migración de las invitaciones caducadas
    When: Sube y baja
    Then: Crea solo `invitation_expiry_notices`, con tope de bloqueo; al bajar la borra
    """
    migracion = _migracion(REVISION_DE_LAS_CADUCADAS)
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)

    migracion.upgrade()
    migracion.downgrade()

    assert [c.args[0] for c in op.create_table.call_args_list] == ["invitation_expiry_notices"]
    assert not op.add_column.called and not op.alter_column.called
    assert "lock_timeout" in op.execute.call_args.args[0]
    assert [c.args[0] for c in op.drop_table.call_args_list] == ["invitation_expiry_notices"]


def test_the_expiry_mapper_knows_the_composite_key_and_the_cascade():
    """Given los mappers / Then clave (invitación, caducidad) y cascada desde `invitations`."""
    start_all_mappers()
    tabla = metadata.tables["invitation_expiry_notices"]

    assert [c.name for c in tabla.primary_key.columns] == ["invitation_id", "expires_at"]
    (clave,) = tabla.c.invitation_id.foreign_keys
    assert (clave.column.table.name, clave.ondelete) == ("invitations", "CASCADE")
