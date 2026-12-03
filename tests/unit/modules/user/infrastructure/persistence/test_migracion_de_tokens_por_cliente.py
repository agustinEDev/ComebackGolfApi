"""
La migración f6c2a8d4b1e3 (ADR-060, PR 7a): el token del otro cliente de Apple en
`user_oauth_accounts` y la hora del siguiente intento en la cola. Aditiva: columnas
NULL-ables sin valor por defecto; cuelga del head de Apple y es el único head.
"""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

from alembic.config import Config
from alembic.script import ScriptDirectory

from src.config.mappers import start_all_mappers
from src.shared.infrastructure.persistence.sqlalchemy.base import metadata

RAIZ = Path(__file__).resolve().parents[6]
REVISION = "f6c2a8d4b1e3"
ESPERADAS = {
    ("user_oauth_accounts", "otro_refresh_token_cifrado"),
    ("user_oauth_accounts", "otro_client_id"),
    ("apple_revocations_pending", "next_attempt_at"),
}


def _migracion():
    fichero = next((RAIZ / "alembic" / "versions").glob(f"{REVISION}_*.py"))
    spec = importlib.util.spec_from_file_location("migracion_de_tokens", fichero)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_migration_hangs_from_the_apple_head_and_is_the_only_head():
    """
    Given: Las migraciones
    When: Se mira esta
    Then: Va tras e3a9c7b5d1f2, y la cadena tiene un solo head que pasa por ella
    """
    scripts = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))

    assert scripts.get_revision(REVISION).down_revision == "e3a9c7b5d1f2"
    heads = scripts.get_heads()
    assert len(heads) == 1
    assert REVISION in {r.revision for r in scripts.iterate_revisions(heads[0], "base")}


def test_migration_upgrade_adds_only_nullable_columns_without_default(monkeypatch):
    """
    Given: La migración
    When: Sube
    Then: Las tres columnas, NULL-ables y sin valor por defecto (la release anterior sigue)
    """
    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)

    migracion.upgrade()

    anadidas = {(ll.args[0], ll.args[1].name): ll.args[1] for ll in op.add_column.call_args_list}
    assert set(anadidas) == ESPERADAS
    assert all(c.nullable is True and c.server_default is None for c in anadidas.values())
    op.create_table.assert_not_called()


def test_migration_downgrade_drops_the_same_columns(monkeypatch):
    """
    Given: La migración
    When: Baja
    Then: Quita exactamente las tres columnas
    """
    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)

    migracion.downgrade()

    assert {ll.args for ll in op.drop_column.call_args_list} == ESPERADAS


def test_mappers_know_the_new_columns_as_nullable():
    """
    Given: Todos los mappers arrancados
    When: Se miran las tablas
    Then: Tienen las columnas nuevas, NULL-ables
    """
    start_all_mappers()

    for tabla, columna in ESPERADAS:
        assert metadata.tables[tabla].c[columna].nullable is True, columna
