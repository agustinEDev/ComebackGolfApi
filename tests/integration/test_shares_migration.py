"""
La migración de los compartidos (f6a8c0e2b4d7, ADR-068), ida y vuelta.

| Caso | Situación                                         | Resultado                             |
|------|---------------------------------------------------|---------------------------------------|
| M1   | Arriba: un compartido válido                      | Se guarda; sus cuentas, vacías por    |
|      |                                                   | defecto                               |
| M2   | Arriba: tema, alcance o huella que no valen, o    | Las CHECK lo impiden                  |
|      | vacía sin fecha de borrado                        |                                       |
| M3   | Abajo y arriba otra vez                           | La tabla se va y vuelve, sin error    |
"""

import json
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.integration.test_activity_events_published_at_migration import (
    _alembic,
    base_desechable,  # noqa: F401
)
from tests.integration.test_delete_trashed_quick_matches_migration import _usuario

pytestmark = pytest.mark.integration

ANTERIOR = "e5b7d9f1a3c6"
COMPARTIDOS = "f6a8c0e2b4d7"
_INSERTA = (
    "INSERT INTO shares (id, fingerprint, kind, scope, target_id, shared_by, theme, language, "
    "time_zone, snapshot, created_at) VALUES (:id, :f, 'STANDINGS', :scope, :t, :u, :theme, "
    "'es', 'Europe/Madrid', CAST(:s AS jsonb), now())"
)


def _datos(usuario: str, **cambios) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "f": uuid.uuid4().hex * 2,
        "scope": "OVERALL",
        "t": str(uuid.uuid4()),
        "u": usuario,
        "theme": "dark",
        "s": json.dumps({"version": 1}),
    } | cambios


@pytest.mark.parametrize(
    "cambio",
    [
        {"theme": "sepia"},
        {"scope": "GALAXY"},
        {"f": "Z" * 64},
        # Sin instantánea, pero sin fecha de borrado: vacía solo cuando el destino se fue
        {"s": None},
    ],
    ids=str,
)
def test_m1_m2_shares_table_accepts_valid_rows_and_checks_the_rest(base_desechable, cambio):  # noqa: F811
    """
    Given: la base hasta la migración
    When: se guarda uno válido y otro con un valor que no vale
    Then: el válido entra con sus cuentas vacías; el otro, IntegrityError
    """
    _alembic(base_desechable, "upgrade", COMPARTIDOS)
    engine = create_engine(base_desechable)
    try:
        with engine.begin() as conn:
            usuario = _usuario(conn)
            conn.execute(text(_INSERTA), _datos(usuario))
            assert conn.execute(text("SELECT player_ids FROM shares")).scalar_one() == []
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(_INSERTA), _datos(usuario, **cambio))
    finally:
        engine.dispose()


def test_m3_downgrade_and_upgrade_again(base_desechable):  # noqa: F811
    """
    Given: la base con la tabla y un compartido
    When: se baja a la anterior y se vuelve a subir
    Then: la tabla se va y vuelve vacía, sin error
    """
    _alembic(base_desechable, "upgrade", COMPARTIDOS)
    engine = create_engine(base_desechable)
    try:
        with engine.begin() as conn:
            conn.execute(text(_INSERTA), _datos(_usuario(conn)))
        _alembic(base_desechable, "downgrade", ANTERIOR)
        with engine.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('shares')")).scalar_one() is None
        _alembic(base_desechable, "upgrade", COMPARTIDOS)
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM shares")).scalar_one() == 0
    finally:
        engine.dispose()
