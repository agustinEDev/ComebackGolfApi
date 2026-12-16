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


async def test_m4_marking_a_share_gone_passes_the_alembic_check(base_desechable):  # noqa: F811
    """
    Given: la base creada por las migraciones (con la CHECK de instantánea y fecha) y un
        compartido guardado por el repositorio
    When: se vacía (su destino se borró) y se guarda
    Then: sin IntegrityError: la instantánea queda en NULL de SQL y con su fecha
    """
    import hashlib
    from datetime import date, datetime
    from uuid import uuid4

    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from src.config.mappers import start_all_mappers
    from src.modules.share.domain.entities.share import Share
    from src.modules.share.domain.value_objects.instantanea import (
        EstadoDelJuego,
        Instantanea,
        MarcadorRyder,
    )
    from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
    from src.modules.share.infrastructure.persistence.sqlalchemy.share_repository import (
        SQLAlchemyShareRepository,
    )
    from src.modules.user.domain.value_objects.language import Language
    from src.modules.user.domain.value_objects.user_id import UserId

    _alembic(base_desechable, "upgrade", "head")
    sincrono = create_engine(base_desechable)
    with sincrono.begin() as conn:
        usuario = _usuario(conn)
    sincrono.dispose()
    start_all_mappers()
    motor = create_async_engine(
        base_desechable.replace("postgresql+psycopg2", "postgresql+asyncpg")
    )
    ahora = datetime(2026, 12, 16, 12, 0)
    compartido = Share.crear(
        huella=hashlib.sha256(uuid4().bytes).hexdigest(),
        kind=ShareKind.STANDINGS,
        scope=ShareScope.OVERALL,
        target_id=uuid4(),
        shared_by=UserId(usuario),
        theme=Theme.DARK,
        idioma=Language.ES,
        zona="Europe/Madrid",
        instantanea=Instantanea(
            "Copa",
            None,
            date(2026, 12, 13),
            EstadoDelJuego.FINAL,
            ahora,
            "Ana",
            MarcadorRyder("A", "B", 1, 0),
        ),
        player_ids=(),
        ahora=ahora,
    )
    try:
        async with AsyncSession(motor, expire_on_commit=False) as sesion:
            repo = SQLAlchemyShareRepository(sesion)
            await repo.add(compartido)
            await sesion.commit()
            compartido.marcar_sin_destino(ahora)
            await repo.update(compartido)
            await sesion.commit()
            fila = (
                await sesion.execute(
                    text("SELECT snapshot IS NULL AS vacia, gone_at FROM shares WHERE id = :id"),
                    {"id": compartido.id.value},
                )
            ).one()
        assert fila.vacia is True and fila.gone_at == ahora
    finally:
        await motor.dispose()


TARJETAS = "a7c9e1f3b5d8"


def test_m5_cards_and_stats_migration_round_trip(base_desechable):  # noqa: F811
    """
    Given: la base con la segunda migración (tarjetas y estadísticas)
    When: se guarda una tarjeta con su jugador y una clasificación, y se baja a la anterior
    Then: arriba entran las dos; al bajar, la tarjeta se borra, la clasificación se queda y
        la columna `subject_id` desaparece; subir otra vez, sin error
    """
    _alembic(base_desechable, "upgrade", TARJETAS)
    engine = create_engine(base_desechable)
    try:
        with engine.begin() as conn:
            usuario = _usuario(conn)
            conn.execute(text(_INSERTA), _datos(usuario))
            conn.execute(
                text(_INSERTA.replace("'STANDINGS'", "'SCORECARD'")),
                _datos(usuario, scope="QUICK_MATCH"),
            )
            conn.execute(text("UPDATE shares SET subject_id = gen_random_uuid()"))
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(_INSERTA.replace("'STANDINGS'", "'PHOTO'")), _datos(usuario))
        _alembic(base_desechable, "downgrade", COMPARTIDOS)
        with engine.connect() as conn:
            assert conn.execute(text("SELECT kind FROM shares")).scalars().all() == ["STANDINGS"]
            columnas = (
                conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns WHERE table_name = 'shares'"
                    )
                )
                .scalars()
                .all()
            )
            assert "subject_id" not in columnas
        _alembic(base_desechable, "upgrade", TARJETAS)
    finally:
        engine.dispose()
