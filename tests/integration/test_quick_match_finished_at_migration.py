"""
La migración de `finished_at` y `reopened_at` (a9c1e3f5b7d2, API #146) sobre partidas
de antes (decisión 1 del dueño, 8 dic 2026):

| Caso | Partida                                 | `finished_at`          |
|------|-----------------------------------------|------------------------|
| M1   | Terminada, tocada en la última semana   | la hora del despliegue |
| M1   | Terminada hace más de una semana        | NULL (no se reabre)    |
| M1   | En juego, pendiente o cancelada         | NULL                   |
|      | Cualquiera                              | `reopened_at` NULL     |
|      | Cualquiera                              | `reopen_count` 0       |
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, text

from tests.integration.test_activity_events_published_at_migration import (
    _alembic,
    base_desechable,  # noqa: F401
)
from tests.integration.test_quick_match_started_at_migration import _campo

ANTERIOR = "d7f9b1c3e5a8"
FINISHED_AT = "a9c1e3f5b7d2"


def _partida(conn, user_id: str, course_id: str, status: str, tocada: datetime) -> str:
    match_id = str(uuid.uuid4())
    conn.execute(
        text(
            "INSERT INTO quick_matches (id, creator_id, golf_course_id, match_format, status, "
            "participants, scorer_ids, hidden_by_participant_ids, "
            "stats_excluded_by_participant_ids, play_mode, created_at, updated_at) "
            "VALUES (:id, :u, :c, 'SINGLES', :s, '[]', '[]', '[]', '[]', 'HANDICAP', :t, :t)"
        ),
        {"id": match_id, "u": user_id, "c": course_id, "s": status, "t": tocada},
    )
    return match_id


def test_m1_only_the_ones_finished_last_week_get_a_window(base_desechable):  # noqa: F811
    _alembic(base_desechable, "upgrade", ANTERIOR)
    ahora = datetime.now(UTC).replace(tzinfo=None)
    engine = create_engine(base_desechable)
    with engine.begin() as conn:
        user_id = str(uuid.uuid4())
        conn.execute(
            text(
                "INSERT INTO users (id, first_name, last_name, email, created_at, updated_at) "
                "VALUES (:id, 'Ana', 'Garcia', :email, now(), now())"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        course_id = conn.execute(text("SELECT id FROM golf_courses LIMIT 1")).scalar() or _campo(
            conn, user_id
        )
        reciente = _partida(conn, user_id, course_id, "COMPLETED", ahora - timedelta(days=2))
        vieja = _partida(conn, user_id, course_id, "COMPLETED", ahora - timedelta(days=8))
        en_juego = _partida(conn, user_id, course_id, "IN_PROGRESS", ahora)
        cancelada = _partida(conn, user_id, course_id, "CANCELLED", ahora)
    engine.dispose()

    _alembic(base_desechable, "upgrade", FINISHED_AT)

    engine = create_engine(base_desechable)
    with engine.connect() as conn:
        filas = {
            i: (f, r, c)
            for i, f, r, c in conn.execute(
                text("SELECT id::text, finished_at, reopened_at, reopen_count FROM quick_matches")
            ).all()
        }
    engine.dispose()
    despliegue = filas[reciente][0]
    assert despliegue is not None
    assert abs(despliegue - ahora) < timedelta(minutes=5)
    assert filas[vieja][0] is None
    assert filas[en_juego][0] is None
    assert filas[cancelada][0] is None
    assert all(r is None for _, r, _ in filas.values())
    # Ninguna se ha reabierto: el contador nace a 0 (máximo 3, API #146)
    assert all(c == 0 for _, _, c in filas.values())
