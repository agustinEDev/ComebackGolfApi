"""
El repositorio de compartidos sobre PostgreSQL (ADR-068).

| Caso | Situación                                            | Resultado                          |
|------|------------------------------------------------------|------------------------------------|
| R1   | Guardar y buscar por huella                          | El mismo, con su instantánea       |
| R2   | Vaciarlo (destino borrado) y volver a leerlo         | Sin instantánea ni cuentas, fecha  |
| R3   | Contar los de una cuenta desde un instante           | Ni de otra ni de antes             |
| R4   | Dos con la misma huella                              | La restricción única lo impide     |
| B23  | Las cuentas que salen                                | Se guardan y se buscan con GIN     |
"""

import hashlib
from datetime import date, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from src.modules.share.domain.entities.share import Share
from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    FilaDeLaTabla,
    Instantanea,
    ModoDeLaTabla,
    TablaDeStrokePlay,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.share.infrastructure.persistence.sqlalchemy.share_repository import (
    SQLAlchemyShareRepository,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.language import Language
from src.modules.user.infrastructure.persistence.sqlalchemy.user_repository import (
    SQLAlchemyUserRepository,
)

pytestmark = pytest.mark.integration

AHORA = datetime(2026, 12, 16, 12, 40)


async def _cuenta(db_session) -> User:
    user = User.create(
        first_name="Ana",
        last_name="Garcia",
        email_str=f"comparte-{uuid4().hex[:8]}@example.com",
        plain_password="ValidPassword123!",
    )
    await SQLAlchemyUserRepository(db_session).save(user)
    await db_session.commit()
    return user


def _compartido(quien: User, huella: str | None = None, ahora: datetime = AHORA) -> Share:
    tabla = TablaDeStrokePlay(
        TipoDeTabla.MEDAL,
        32,
        ModoDeLaTabla.WINDOW,
        (FilaDeLaTabla(14, False, "Ana G.", 1, 87, 73, True),),
    )
    return Share.crear(
        huella=huella or hashlib.sha256(uuid4().bytes).hexdigest(),
        kind=ShareKind.STANDINGS,
        scope=ShareScope.OVERALL,
        target_id=uuid4(),
        shared_by=quien.id,
        theme=Theme.LIGHT,
        idioma=Language.EN,
        zona="Europe/Madrid",
        instantanea=Instantanea(
            "Copa", None, date(2026, 12, 13), EstadoDelJuego.LIVE, AHORA, "Ana", tabla
        ),
        player_ids=(quien.id,),
        ahora=ahora,
    )


async def test_r1_add_then_find_by_fingerprint_returns_the_same(db_session):
    """
    Given: un compartido guardado
    When: se busca por su huella
    Then: el mismo, con su instantánea, su idioma y sus cuentas
    """
    ana = await _cuenta(db_session)
    compartido = _compartido(ana)
    repo = SQLAlchemyShareRepository(db_session)
    await repo.add(compartido)
    await db_session.commit()
    db_session.expunge_all()

    leido = await repo.find_by_huella(compartido.huella)

    assert leido is not None
    assert leido.instantanea == compartido.instantanea
    assert (leido.idioma, leido.theme, leido.zona) == (Language.EN, Theme.LIGHT, "Europe/Madrid")
    assert leido.player_ids == (ana.id,)
    assert await repo.find_by_huella("f" * 64) is None


async def test_r2_mark_gone_and_read_again_has_no_snapshot(db_session):
    """
    Given: un compartido guardado
    When: se vacía y se guarda
    Then: al leerlo, sin instantánea ni cuentas y con la fecha
    """
    ana = await _cuenta(db_session)
    compartido = _compartido(ana)
    repo = SQLAlchemyShareRepository(db_session)
    await repo.add(compartido)
    await db_session.commit()

    compartido.marcar_sin_destino(AHORA + timedelta(days=1))
    await repo.update(compartido)
    await db_session.commit()
    db_session.expunge_all()

    leido = await repo.find_by_huella(compartido.huella)
    assert leido.instantanea is None and leido.player_ids == ()
    assert leido.gone_at == AHORA + timedelta(days=1)


async def test_r3_count_created_by_since_counts_only_its_recent_ones(db_session):
    """
    Given: dos de Ana (uno de hace dos días) y uno de Bea
    When: se cuentan los de Ana del último día
    Then: uno
    """
    ana, bea = await _cuenta(db_session), await _cuenta(db_session)
    repo = SQLAlchemyShareRepository(db_session)
    await repo.add(_compartido(ana))
    await repo.add(_compartido(ana, ahora=AHORA - timedelta(days=2)))
    await repo.add(_compartido(bea))
    await db_session.commit()

    assert await repo.count_created_by_since(ana.id, AHORA - timedelta(days=1)) == 1


async def test_r4_two_with_the_same_fingerprint_are_rejected(db_session):
    """Given: una huella ya guardada When: se guarda otra igual Then: IntegrityError."""
    ana = await _cuenta(db_session)
    repo = SQLAlchemyShareRepository(db_session)
    await repo.add(_compartido(ana, "a" * 64))
    await db_session.commit()

    await repo.add(_compartido(ana, "a" * 64))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_b23_player_ids_are_searchable(db_session):
    """
    Given: un compartido donde sale Ana
    When: se buscan las instantáneas donde sale (lo que hará el borrado de su cuenta)
    Then: sale ese
    """
    ana = await _cuenta(db_session)
    compartido = _compartido(ana)
    await SQLAlchemyShareRepository(db_session).add(compartido)
    await db_session.commit()

    filas = await db_session.execute(
        text("SELECT id FROM shares WHERE player_ids @> ARRAY[CAST(:u AS varchar)]"),
        {"u": str(ana.id.value)},
    )

    assert [f.id for f in filas] == [compartido.id.value]


async def test_g1_g2_deleting_an_account_removes_its_shares_and_its_name_from_others(db_session):
    """
    Given: Ana compartió uno; Bea compartió uno donde sale Ana (en segunda fila) y Luis
    When: se borran los datos de Ana (el borrado de su cuenta)
    Then: el de Ana ya no está; en el de Bea, Ana pasa a «Jugador» y sale de `player_ids`;
        Luis, igual
    """
    from dataclasses import replace

    from src.modules.share.infrastructure.persistence.borrado import (
        SQLAlchemyCompartidosDeLaCuenta,
    )

    ana, bea, luis = await _cuenta(db_session), await _cuenta(db_session), await _cuenta(db_session)
    repo = SQLAlchemyShareRepository(db_session)
    # El suyo la nombra a ella misma (sale en su propia franja): se borra, no se anonimiza
    suyo = _compartido(ana)
    de_bea = _compartido(bea)
    tabla = de_bea.instantanea.contenido
    filas = (
        replace(tabla.filas[0], nombre="Luis P."),
        replace(tabla.filas[0], nombre="Ana G.", puesto=15),
    )
    de_bea.instantanea = replace(de_bea.instantanea, contenido=replace(tabla, filas=filas))
    de_bea.idioma = Language.ES
    de_bea.player_ids = (luis.id, ana.id)
    await repo.add(suyo)
    await repo.add(de_bea)
    await db_session.commit()

    cuentas = await SQLAlchemyCompartidosDeLaCuenta(db_session).borra_los_de(ana.id)
    await db_session.commit()
    db_session.expunge_all()

    assert cuentas == {"shares": 1, "shares_anonymized": 1}
    assert await repo.find_by_huella(suyo.huella) is None
    leido = await repo.find_by_huella(de_bea.huella)
    assert [f.nombre for f in leido.instantanea.contenido.filas] == ["Luis P.", "Jugador"]
    assert leido.player_ids == (luis.id, None)
