"""
La migración de los enlaces personales (c3e5a7b9d1f2, ADR-067), ida y vuelta con datos.

| Caso | Situación                                         | Resultado                               |
|------|---------------------------------------------------|-----------------------------------------|
| M1   | Al subir: uno de grupo vivo de una partida rápida | Anulado                                 |
| M2   | Al subir: uno de grupo vivo de un torneo          | Sigue vivo                              |
| M3   | Arriba, dos personales vivos de una partida y el  | Caben; y el INSERT de la versión        |
|      | INSERT con el ON CONFLICT de la versión anterior  | anterior funciona (despliegue sin corte)|
| M4   | Al bajar: uno personal vivo                       | Anulado; los demás igual                |
| M5   | Subir otra vez                                    | Sin error; el índice único, el de       |
|      |                                                   | siempre, y el de `used_by`              |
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


def _enlace(conn, kind: str, creador: str, partida: str | None = None) -> str:
    """Uno de grupo; con `partida`, uno personal (su hueco en `target_id`)."""
    enlace = str(uuid.uuid4())
    columnas = ", parent_target_id" if partida else ""
    valor = ", :partida" if partida else ""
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
            "partida": partida,
        },
    )
    return enlace


def _como_la_version_anterior(conn, creador: str) -> None:
    """El INSERT de crear un enlace de la versión anterior, con su ON CONFLICT."""
    conn.execute(
        text(
            "INSERT INTO invite_links (id, target_kind, target_id, created_by, created_at, "
            "requires_approval) VALUES (:id, 'COMPETITION', :t, :c, now(), false) "
            "ON CONFLICT (target_kind, target_id) WHERE revoked_at IS NULL DO NOTHING"
        ),
        {"id": str(uuid.uuid4()), "t": str(uuid.uuid4()), "c": creador},
    )


def _anulados(conn) -> dict[str, bool]:
    filas = conn.execute(text("SELECT id, revoked_at IS NOT NULL AS anulado FROM invite_links"))
    return {str(f.id): f.anulado for f in filas}


def test_up_and_down_with_data_and_the_old_version_still_inserting(
    base_desechable,  # noqa: F811
):
    _alembic(base_desechable, "upgrade", ANTERIOR)
    engine = create_engine(base_desechable)
    with engine.begin() as conn:
        ana = _usuario(conn)
        de_partida = _enlace(conn, "QUICK_MATCH", ana)
        de_torneo = _enlace(conn, "COMPETITION", ana)

    _alembic(base_desechable, "upgrade", PERSONALES)
    partida = str(uuid.uuid4())
    with engine.begin() as conn:
        subida = _anulados(conn)
        personales = [_enlace(conn, "QUICK_MATCH", ana, partida) for _ in range(2)]
        _como_la_version_anterior(conn, ana)

    _alembic(base_desechable, "downgrade", ANTERIOR)
    with engine.begin() as conn:
        bajada = {k: v for k, v in _anulados(conn).items() if k in {de_partida, *personales}}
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
    assert bajada == {de_partida: True, **dict.fromkeys(personales, True)}
    assert indices["uq_invite_links_live_target"].endswith("WHERE (revoked_at IS NULL)")
    assert "used_by IS NOT NULL" in indices["ix_invite_links_used_by"]
