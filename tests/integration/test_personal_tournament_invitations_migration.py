"""
La migración de las invitaciones personales (d4a6c8e0b2f4, ADR-067), ida y vuelta.

| Caso | Situación                                         | Resultado                               |
|------|---------------------------------------------------|-----------------------------------------|
| N1   | Arriba: una personal (sin correo, con nombre)      | Cabe                                    |
| N2   | Arriba: una sin correo ni nombre                  | La rechaza la comprobación              |
| N3   | Al bajar                                          | La personal se borra; la de correo,     |
|      |                                                   | intacta; subir otra vez, sin error      |
"""

import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.integration.test_activity_events_published_at_migration import (
    _alembic,
    base_desechable,  # noqa: F401
)
from tests.integration.test_delete_trashed_quick_matches_migration import _usuario

ANTERIOR = "c3e5a7b9d1f2"
PERSONALES = "d4a6c8e0b2f4"


def _competicion(conn, creador: str) -> str:
    competicion = str(uuid.uuid4())
    conn.execute(
        text(
            "INSERT INTO competitions (id, creator_id, name, start_date, end_date, "
            "country_code, play_mode, created_at, updated_at) VALUES (:id, :c, 'Copa', "
            "'2026-12-20', '2026-12-21', 'ES', 'SCRATCH', now(), now())"
        ),
        {"id": competicion, "c": creador},
    )
    return competicion


def _invitacion(conn, competicion, creador, correo=None, nombre=None) -> str:
    invitacion = str(uuid.uuid4())
    conn.execute(
        text(
            "INSERT INTO invitations (id, competition_id, inviter_id, invitee_email, invitee_name, "
            "status, expires_at, created_at, updated_at) VALUES (:id, :comp, :inv, :correo, "
            ":nombre, 'PENDING', now() + interval '7 days', now(), now())"
        ),
        {"id": invitacion, "comp": competicion, "inv": creador, "correo": correo, "nombre": nombre},
    )
    return invitacion


def test_migrate_up_and_down_personal_refused_without_name_deleted_on_downgrade(base_desechable):  # noqa: F811
    """
    Given: la migración aplicada, con una invitación personal y otra por correo
    When: se inserta una sin correo ni nombre, y se baja y se vuelve a subir
    Then: la de sin nada, IntegrityError; al bajar, la personal se borra y la de correo queda
    """
    _alembic(base_desechable, "upgrade", PERSONALES)
    engine = create_engine(base_desechable)
    with engine.begin() as conn:
        ana = _usuario(conn)
        competicion = _competicion(conn, ana)
        personal = _invitacion(conn, competicion, ana, nombre="Juan")
        por_correo = _invitacion(conn, competicion, ana, correo="juan@example.com")
    with pytest.raises(IntegrityError), engine.begin() as conn:
        _invitacion(conn, competicion, ana)

    _alembic(base_desechable, "downgrade", ANTERIOR)
    with engine.begin() as conn:
        quedan = {str(f.id) for f in conn.execute(text("SELECT id FROM invitations"))}
    _alembic(base_desechable, "upgrade", PERSONALES)
    engine.dispose()

    assert personal not in quedan and por_correo in quedan


def test_mapper_invitations_check_same_as_migration():
    """
    Given: la tabla de invitaciones del mapper (la que crean los tests sin migraciones)
    When: se buscan sus restricciones CHECK
    Then: tiene la de la migración, con su nombre y su expresión: una invitación sin correo ni
          nombre no entra tampoco ahí
    """
    from sqlalchemy import CheckConstraint

    from src.modules.competition.infrastructure.persistence.sqlalchemy.mappers import (
        invitations_table,
    )

    checks = {
        c.name: str(c.sqltext)
        for c in invitations_table.constraints
        if isinstance(c, CheckConstraint)
    }

    assert checks.get("ck_invitations_email_or_name") == (
        "invitee_email IS NOT NULL OR invitee_name IS NOT NULL"
    )
