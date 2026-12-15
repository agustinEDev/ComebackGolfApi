"""
La migración de la partida del asistente (e5b7d9f1a3c6, ADR-067), ida y vuelta.

| Caso | Situación                                          | Resultado                              |
|------|----------------------------------------------------|----------------------------------------|
| Z1   | Arriba: una partida de antes                       | `from_wizard` false                    |
| Z2   | Al bajar: una pendiente del asistente con su       | Se borra (y la cancelada con un sitio  |
|      | (y una cancelada con un sitio preparado)           | preparado), su enlace queda anulado y el|
|      | enlace y el aviso al creador de quien entró, una   | aviso se olvida; la empezada, la de    |
|      | empezada del asistente y una de antes              | antes y su aviso, intactos; subir otra |
|      |                                                    | vez, sin error                         |
"""

import json
import uuid

from sqlalchemy import create_engine, text

from tests.integration.test_activity_events_published_at_migration import (
    _alembic,
    base_desechable,  # noqa: F401
)
from tests.integration.test_delete_trashed_quick_matches_migration import (
    _evento,
    _jugador,
    _usuario,
)
from tests.integration.test_quick_match_started_at_migration import _campo

ANTERIOR = "d4a6c8e0b2f4"
ASISTENTE = "e5b7d9f1a3c6"


def _partida(conn, campo, creador, estado, del_asistente=None, sitio=False) -> str:
    match_id = str(uuid.uuid4())
    columnas = ", from_wizard" if del_asistente is not None else ""
    valor = ", :w" if del_asistente is not None else ""
    conn.execute(
        text(
            "INSERT INTO quick_matches (id, creator_id, golf_course_id, scoring_format, status, "
            "participants, scorer_ids, hidden_by_participant_ids, "
            f"stats_excluded_by_participant_ids, play_mode, created_at, updated_at{columnas}) "
            "VALUES (:id, :u, :c, 'STABLEFORD', :s, CAST(:p AS jsonb), '[]', '[]', '[]', "
            f"'HANDICAP', now(), now(){valor})"
        ),
        {
            "id": match_id,
            "u": creador,
            "c": campo,
            "s": estado,
            "p": json.dumps(
                [
                    _jugador(creador),
                    *(
                        [
                            {
                                "participant_id": str(uuid.uuid4()),
                                "user_id": None,
                                "first_name": None,
                                "last_name": None,
                                "reserved_for_link": True,
                                "prepared": True,
                            }
                        ]
                        if sitio
                        else []
                    ),
                ]
            ),
            "w": del_asistente,
        },
    )
    return match_id


def _enlace(conn, partida, creador) -> str:
    enlace = str(uuid.uuid4())
    conn.execute(
        text(
            "INSERT INTO invite_links (id, target_kind, target_id, parent_target_id, created_by, "
            "created_at) VALUES (:id, 'QUICK_MATCH', :hueco, :m, :u, now())"
        ),
        {"id": enlace, "hueco": str(uuid.uuid4()), "m": partida, "u": creador},
    )
    return enlace


def test_migrate_from_wizard_up_default_and_down_deletes_wizard_pending(
    base_desechable,  # noqa: F811
):
    """
    Z1, Z2. Given la migración aplicada, con una partida de antes (sin la columna)
    When: se mira su marca; se crean una pendiente del asistente con su enlace y una empezada
          del asistente; se baja y se vuelve a subir
    Then: la de antes, sin marca; al bajar, la pendiente del asistente se borra y su enlace
          queda anulado; las demás, intactas
    """
    _alembic(base_desechable, "upgrade", ANTERIOR)
    engine = create_engine(base_desechable)
    with engine.begin() as conn:
        ana = _usuario(conn)
        campo = _campo(conn, ana)
        de_antes = _partida(conn, campo, ana, "PENDING")
    _alembic(base_desechable, "upgrade", ASISTENTE)
    with engine.begin() as conn:
        marca = conn.scalar(
            text("SELECT from_wizard FROM quick_matches WHERE id = :id"), {"id": de_antes}
        )
        pendiente = _partida(conn, campo, ana, "PENDING", del_asistente=True)
        enlace = _enlace(conn, pendiente, ana)
        empezada = _partida(conn, campo, ana, "IN_PROGRESS", del_asistente=True)
        # Cancelada con un sitio preparado: la versión anterior no sabría leerlo
        cancelada = _partida(conn, campo, ana, "CANCELLED", del_asistente=True, sitio=True)
        for partida in (pendiente, empezada):
            _evento(
                conn,
                ana,
                "INVITE_LINK_SLOT_CLAIMED",
                str(uuid.uuid4()),
                {"quick_match_id": partida},
            )

    _alembic(base_desechable, "downgrade", ANTERIOR)
    with engine.begin() as conn:
        quedan = {str(f.id) for f in conn.execute(text("SELECT id FROM quick_matches"))}
        anulado = conn.scalar(
            text("SELECT revoked_at FROM invite_links WHERE id = :id"), {"id": enlace}
        )
        avisos = {
            f.partida
            for f in conn.execute(
                text(
                    "SELECT payload->>'quick_match_id' AS partida FROM activity_events "
                    "WHERE type = 'INVITE_LINK_SLOT_CLAIMED'"
                )
            )
        }
    _alembic(base_desechable, "upgrade", ASISTENTE)
    engine.dispose()

    assert marca is False
    assert pendiente not in quedan
    assert cancelada not in quedan
    assert {de_antes, empezada} <= quedan
    assert anulado is not None
    assert avisos == {empezada}
