"""
La migración d7f9b1c3e5a8 (ADR-063, decisión del dueño del 5 dic 2026): `push_outbox` sin
clave ajena a `users`.

Encolar con la clave ajena tomaba FOR KEY SHARE sobre la fila de la cuenta, después de que
la causa bloqueara las suyas (una invitación FOR UPDATE); borrar una cuenta bloquea la
cuenta y después borra sus invitaciones (el orden de ADR-059). Las dos a la vez se
esperaban en cruz (40P01). Sin la clave, encolar no toca `users`; las filas de una cuenta
las borra su anonimización (el borrador de datos del módulo de usuarios), y lo que aun así
quede de una cuenta sin tokens el envío lo descarta y la purga se lo lleva.
"""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

from alembic.config import Config
from alembic.script import ScriptDirectory

from src.config.dependencies.comun import get_anonimiza_la_cuenta
from src.config.mappers import start_all_mappers
from src.modules.competition.infrastructure.persistence.sqlalchemy.datos_personales_de_competicion import (
    SQLAlchemyDatosPersonalesDeCompeticion,
)
from src.modules.user.infrastructure.persistence.sqlalchemy import datos_personales_de_usuario
from src.modules.user.infrastructure.persistence.sqlalchemy.datos_personales_de_usuario import (
    SQLAlchemyColaDeAvisosDeLaCuenta,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.push_outbox_mapper import (
    push_outbox_table,
)
from src.shared.infrastructure.persistence.sqlalchemy.base import metadata

RAIZ = Path(__file__).resolve().parents[6]
REVISION = "d7f9b1c3e5a8"


def _migracion():
    fichero = next((RAIZ / "alembic" / "versions").glob(f"{REVISION}_*.py"))
    spec = importlib.util.spec_from_file_location("migracion_cola_sin_clave", fichero)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _ejecuta(monkeypatch, paso: str):
    migracion = _migracion()
    op = MagicMock()
    monkeypatch.setattr(migracion, "op", op)
    getattr(migracion, paso)()
    return op


def test_hangs_from_the_previous_head_and_is_the_only_head():
    """Given las migraciones / Then va tras b6d8f0a2c4e7 y el único head pasa por ella."""
    scripts = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))

    assert scripts.get_revision(REVISION).down_revision == "b6d8f0a2c4e7"
    heads = scripts.get_heads()
    assert len(heads) == 1
    assert REVISION in {r.revision for r in scripts.iterate_revisions(heads[0], "base")}


def test_upgrade_only_drops_the_foreign_key_with_a_lock_timeout(monkeypatch):
    """Given la migración / When sube / Then quita solo la clave ajena, con tope de espera."""
    op = _ejecuta(monkeypatch, "upgrade")

    assert [c.args for c in op.drop_constraint.call_args_list] == [
        ("push_outbox_user_id_fkey", "push_outbox")
    ]
    assert op.drop_constraint.call_args.kwargs == {"type_": "foreignkey"}
    assert "lock_timeout" in op.execute.call_args_list[0].args[0]
    assert not op.drop_table.called
    assert not op.drop_index.called


def test_downgrade_puts_the_cascade_back(monkeypatch):
    """Given la migración / When baja / Then la clave ajena vuelve, en cascada."""
    op = _ejecuta(monkeypatch, "downgrade")

    (llamada,) = op.create_foreign_key.call_args_list
    assert llamada.args == (
        "push_outbox_user_id_fkey",
        "push_outbox",
        "users",
        ["user_id"],
        ["id"],
    )
    assert llamada.kwargs == {"ondelete": "CASCADE"}


def test_the_mapper_has_no_foreign_key_but_keeps_the_index():
    """Given el mapper / Then sin clave ajena a `users`, con su índice por usuario."""
    start_all_mappers()
    tabla = metadata.tables["push_outbox"]

    assert tabla.c.user_id.foreign_keys == set()
    assert "ix_push_outbox_user_id" in {i.name for i in tabla.indexes}


def test_anonymising_an_account_deletes_its_outbox_rows_last():
    """
    Given los borradores con los que se monta la anonimización en producción
    Then el último borra la cola, después de las invitaciones: una causa que ya bloqueó su
         invitación y encola junta su BADGE con el que espera, y si el borrado lo hubiera
         bloqueado antes se esperarían en cruz
    """
    anonimiza = get_anonimiza_la_cuenta(actividad=MagicMock(), session=MagicMock())
    borradores = anonimiza._borradores

    assert isinstance(borradores[-1], SQLAlchemyColaDeAvisosDeLaCuenta)
    assert any(isinstance(b, SQLAlchemyDatosPersonalesDeCompeticion) for b in borradores[:-1])
    assert push_outbox_table not in datos_personales_de_usuario._TABLAS_QUE_SE_BORRAN
