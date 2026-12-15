"""
La migración de los enlaces personales (c3e5a7b9d1f2, ADR-067), ida y vuelta con datos.

| Caso | Situación                                         | Resultado                               |
|------|---------------------------------------------------|-----------------------------------------|
| M1   | Al subir: uno de grupo vivo de una partida rápida | Anulado                                 |
| M2   | Al subir: uno de grupo vivo de un torneo          | Sigue vivo                              |
| M3   | Al bajar: uno personal vivo                       | Anulado (sin la columna chocaría con el |
|      |                                                   | de grupo de su partida); los demás igual|
| M4   | Subir otra vez                                    | Sin error                               |
| M5   | Arriba, los índices                               | Uno de grupo vivo por destino, uno      |
|      |                                                   | personal por hueco, y el de `used_by`   |
"""

import uuid

from sqlalchemy import create_engine, text

from tests.integration.test_activity_events_published_at_migration import (
    _alembic,
    base_desechable,  # noqa: F401
)
from tests.integration.test_delete_trashed_quick_matches_migration import _usuario

ANTERIOR = "a9c1e3f5b7d8"
PERSONALES = "c3e5a7b9d1f2"


def _enlace(conn, kind: str, creador: str, personal_for: str | None = None) -> str:
    enlace = str(uuid.uuid4())
    columnas = ", personal_for" if personal_for else ""
    valor = ", :hueco" if personal_for else ""
    conn.execute(
        text(
            f"INSERT INTO invite_links (id, target_kind, target_id, created_by, created_at"
            f"{columnas}) VALUES (:id, :kind, :destino, :creador, now(){valor})"
        ),
        {
            "id": enlace,
            "kind": kind,
            "destino": str(uuid.uuid4()),
            "creador": creador,
            "hueco": personal_for,
        },
    )
    return enlace


def _anulados(conn) -> dict[str, bool]:
    filas = conn.execute(text("SELECT id, revoked_at IS NOT NULL AS anulado FROM invite_links"))
    return {str(f.id): f.anulado for f in filas}


def test_up_revokes_quick_match_group_links_and_down_revokes_personal_ones(
    base_desechable,  # noqa: F811
):
    _alembic(base_desechable, "upgrade", ANTERIOR)
    engine = create_engine(base_desechable)
    with engine.begin() as conn:
        ana = _usuario(conn)
        de_partida = _enlace(conn, "QUICK_MATCH", ana)
        de_torneo = _enlace(conn, "COMPETITION", ana)

    _alembic(base_desechable, "upgrade", PERSONALES)
    with engine.begin() as conn:
        subida = _anulados(conn)
        personal = _enlace(conn, "QUICK_MATCH", ana, personal_for=str(uuid.uuid4()))

    _alembic(base_desechable, "downgrade", ANTERIOR)
    with engine.begin() as conn:
        bajada = _anulados(conn)
    _alembic(base_desechable, "upgrade", PERSONALES)
    with engine.begin() as conn:
        indices = {
            f.indexname: f.indexdef
            for f in conn.execute(
                text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'invite_links'")
            )
        }
    engine.dispose()

    assert subida == {de_partida: True, de_torneo: False}
    assert bajada == {de_partida: True, de_torneo: False, personal: True}
    assert "personal_for IS NULL" in indices["uq_invite_links_live_target"]
    assert "personal_for IS NOT NULL" in indices["uq_invite_links_live_personal"]
    assert "used_by IS NOT NULL" in indices["ix_invite_links_used_by"]
