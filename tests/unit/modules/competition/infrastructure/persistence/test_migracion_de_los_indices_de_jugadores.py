"""
La migración d5a9b3e7f2c4 (ADR-063): los índices GIN de los jugadores de un partido, sin
bloquear escrituras y sin dar por bueno uno que quedó inválido.
"""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

from alembic.config import Config
from alembic.script import ScriptDirectory

RAIZ = Path(__file__).resolve().parents[6]
REVISION = "d5a9b3e7f2c4"


def _migracion():
    fichero = next((RAIZ / "alembic" / "versions").glob(f"{REVISION}_*.py"))
    spec = importlib.util.spec_from_file_location("migracion_de_los_indices", fichero)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_migration_follows_push_tokens_and_is_the_only_head():
    """Given las migraciones / Then va tras c4f8a2d6e1b9 y el único head pasa por ella."""
    scripts = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))

    assert scripts.get_revision(REVISION).down_revision == "c4f8a2d6e1b9"
    heads = scripts.get_heads()
    assert len(heads) == 1
    assert REVISION in {r.revision for r in scripts.iterate_revisions(heads[0], "base")}


def _sentencias(migracion, op) -> list[str]:
    return [c.args[0] for c in op.execute.call_args_list]


def test_migration_creates_both_gin_indexes_concurrently_and_drops_invalid_ones(monkeypatch):
    """
    Given: Uno de los dos índices quedó inválido de un intento anterior
    When: Sube
    Then: Lo borra antes de crearlo; crea los dos GIN jsonb_path_ops CONCURRENTLY, fuera
          de la transacción
    """
    migracion = _migracion()
    op = MagicMock()
    op.get_context.return_value.as_sql = False
    op.get_bind.return_value.execute.return_value.scalar.side_effect = [1, None]
    monkeypatch.setattr(migracion, "op", op)

    migracion.upgrade()

    sentencias = _sentencias(migracion, op)
    assert sentencias == [
        "DROP INDEX CONCURRENTLY IF EXISTS ix_matches_team_a_players_gin",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_matches_team_a_players_gin "
        "ON matches USING gin (team_a_players jsonb_path_ops)",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_matches_team_b_players_gin "
        "ON matches USING gin (team_b_players jsonb_path_ops)",
    ]
    op.get_context.return_value.autocommit_block.assert_called_once()


def test_migration_offline_emits_the_drop_without_asking(monkeypatch):
    """Given modo offline (sin conexión) / When sube / Then emite los DROP sin consultar."""
    migracion = _migracion()
    op = MagicMock()
    op.get_context.return_value.as_sql = True
    monkeypatch.setattr(migracion, "op", op)

    migracion.upgrade()

    assert not op.get_bind.called
    assert sum("DROP INDEX" in s for s in _sentencias(migracion, op)) == 2


def test_migration_downgrade_drops_both_concurrently(monkeypatch):
    """Given la migración / When baja / Then borra los dos, concurrentemente."""
    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)

    migracion.downgrade()

    assert _sentencias(migracion, op) == [
        "DROP INDEX CONCURRENTLY IF EXISTS ix_matches_team_a_players_gin",
        "DROP INDEX CONCURRENTLY IF EXISTS ix_matches_team_b_players_gin",
    ]
