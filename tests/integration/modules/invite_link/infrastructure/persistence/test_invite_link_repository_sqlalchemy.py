"""
El repositorio de enlaces sobre PostgreSQL (ADR-066): nunca dos vivos por destino.

| Caso | Situación                                            | Resultado                       |
|------|------------------------------------------------------|---------------------------------|
| R1   | Alta con otro vivo del mismo destino (dos a la vez)  | No falla: devuelve el vivo      |
| R2   | Anular y dar de alta otro en la misma transacción    | El nuevo queda vivo, el viejo no|
| R3   | Dos vivos a mano para el mismo destino               | El índice único lo impide       |
| R4   | Contar los creados por uno desde un instante         | Vivos y anulados; ni de otro ni |
|      |                                                      | de antes                        |
"""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.invite_link.infrastructure.persistence.sqlalchemy.invite_link_repository import (
    SQLAlchemyInviteLinkRepository,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.infrastructure.persistence.sqlalchemy.user_repository import (
    SQLAlchemyUserRepository,
)

pytestmark = pytest.mark.integration

AHORA = datetime(2026, 12, 10, 9, 0)
COMP = InviteTargetKind.COMPETITION


async def _creador(db_session) -> User:
    user = User.create(
        first_name="Ana",
        last_name="Garcia",
        email_str=f"enlace-{uuid4().hex[:8]}@example.com",
        plain_password="ValidPassword123!",
    )
    await SQLAlchemyUserRepository(db_session).save(user)
    await db_session.commit()
    return user


async def test_add_when_one_is_live_returns_the_live_one(db_session):
    """
    Given: un enlace vivo a un torneo
    When: se da de alta otro para el mismo torneo (lo que pasa con dos peticiones a la vez)
    Then: no falla y devuelve el vivo; sigue habiendo uno
    """
    ana = await _creador(db_session)
    torneo = uuid4()
    repo = SQLAlchemyInviteLinkRepository(db_session)
    primero = await repo.add_unless_one_is_live(InviteLink.create(COMP, torneo, ana.id, AHORA))
    await db_session.commit()

    segundo = await repo.add_unless_one_is_live(InviteLink.create(COMP, torneo, ana.id, AHORA))
    await db_session.commit()

    assert segundo.id == primero.id
    assert (await repo.find_live_for_target(COMP, torneo)).id == primero.id


async def test_revoke_then_add_in_same_transaction_keeps_new_one_live(db_session):
    """
    Given: un enlace vivo
    When: en una transacción se anula y se da de alta otro (sacar otro)
    Then: el nuevo es el vivo y el viejo queda anulado
    """
    ana = await _creador(db_session)
    torneo = uuid4()
    repo = SQLAlchemyInviteLinkRepository(db_session)
    viejo = await repo.add_unless_one_is_live(InviteLink.create(COMP, torneo, ana.id, AHORA))
    await db_session.commit()

    viejo.revoke(AHORA)
    await repo.update(viejo)
    nuevo = await repo.add_unless_one_is_live(InviteLink.create(COMP, torneo, ana.id, AHORA))
    await db_session.commit()

    assert nuevo.id != viejo.id
    assert (await repo.find_live_for_target(COMP, torneo)).id == nuevo.id
    assert (await repo.find_by_id(viejo.id)).revoked_at == AHORA


async def test_two_live_links_for_same_target_are_rejected_by_index(db_session):
    """
    Given: un enlace vivo
    When: se mete otro vivo del mismo destino sin pasar por el repositorio
    Then: el índice único parcial lo rechaza
    """
    ana = await _creador(db_session)
    torneo = uuid4()
    db_session.add(InviteLink.create(COMP, torneo, ana.id, AHORA))
    await db_session.commit()

    db_session.add(InviteLink.create(COMP, torneo, ana.id, AHORA))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_deleting_account_revokes_only_its_live_links(db_session):
    """
    Given: dos enlaces vivos y uno ya anulado de Ana, y uno vivo de Bea
    When: se borra la cuenta de Ana (su borrador de datos)
    Then: los dos vivos de Ana quedan anulados (2 filas); el anulado conserva su fecha y
          el de Bea sigue vivo
    """
    from src.modules.invite_link.infrastructure.persistence.sqlalchemy.enlaces_de_la_cuenta import (
        SQLAlchemyEnlacesDeLaCuenta,
    )

    ana, bea = await _creador(db_session), await _creador(db_session)
    repo = SQLAlchemyInviteLinkRepository(db_session)
    vivos = [
        await repo.add_unless_one_is_live(InviteLink.create(COMP, uuid4(), ana.id, AHORA))
        for _ in range(2)
    ]
    anulado = await repo.add_unless_one_is_live(InviteLink.create(COMP, uuid4(), ana.id, AHORA))
    anulado.revoke(datetime(2026, 1, 1))
    await repo.update(anulado)
    de_bea = await repo.add_unless_one_is_live(InviteLink.create(COMP, uuid4(), bea.id, AHORA))
    await db_session.commit()

    filas = await SQLAlchemyEnlacesDeLaCuenta(db_session).borra_los_de(ana.id)
    await db_session.commit()

    fechas = dict(
        (
            await db_session.execute(
                text("select id, revoked_at from invite_links"),
            )
        ).all()
    )
    assert filas == {"invite_links": 2}
    assert all(fechas[v.id.value] is not None for v in vivos)
    assert fechas[anulado.id.value] == datetime(2026, 1, 1)
    assert fechas[de_bea.id.value] is None


async def test_count_created_by_since_counts_only_his_recent_links(db_session):
    """
    Given: Ana con uno vivo y uno anulado de ahora, uno de hace dos días, y Bea con uno
    When: se cuentan los de Ana desde hace un día
    Then: 2: vivos y anulados cuentan; los de antes y los de Bea, no (R4)
    """
    ana, bea = await _creador(db_session), await _creador(db_session)
    repo = SQLAlchemyInviteLinkRepository(db_session)
    anulado = InviteLink.create(COMP, uuid4(), ana.id, AHORA)
    anulado.revoke(AHORA)
    for link in (
        InviteLink.create(COMP, uuid4(), ana.id, AHORA),
        anulado,
        InviteLink.create(COMP, uuid4(), ana.id, AHORA - timedelta(days=2)),
        InviteLink.create(COMP, uuid4(), bea.id, AHORA),
    ):
        await repo.add_unless_one_is_live(link)
    await db_session.commit()

    assert await repo.count_created_by_since(ana.id, AHORA - timedelta(days=1)) == 2


async def test_last_for_target_ties_on_the_same_instant_by_id(db_session):
    """
    Given: dos enlaces del mismo torneo creados en el mismo instante (el primero anulado), y
           uno de otro torneo después
    When: se pide el último del torneo
    Then: el de id mayor, siempre el mismo (R5): de él se hereda la aprobación
    """
    ana = await _creador(db_session)
    torneo = uuid4()
    repo = SQLAlchemyInviteLinkRepository(db_session)
    primero = await repo.add_unless_one_is_live(InviteLink.create(COMP, torneo, ana.id, AHORA))
    primero.revoke(AHORA)
    await repo.update(primero)
    segundo = await repo.add_unless_one_is_live(InviteLink.create(COMP, torneo, ana.id, AHORA))
    await repo.add_unless_one_is_live(
        InviteLink.create(COMP, uuid4(), ana.id, AHORA + timedelta(hours=1))
    )
    await db_session.commit()

    ultimo = await repo.last_for_target(COMP, torneo)

    assert ultimo.id == max(primero.id, segundo.id, key=lambda i: i.value)


async def test_last_for_target_takes_the_latest_even_with_lower_id(db_session):
    """
    Given: dos del torneo a horas distintas, el más viejo con el id MAYOR (fijos)
    When: el último
    Then: el más reciente, aunque su id sea menor: manda la fecha (R5)
    """
    ana = await _creador(db_session)
    torneo = uuid4()
    repo = SQLAlchemyInviteLinkRepository(db_session)
    viejo_id = InviteLinkId("ffffffff-ffff-4fff-bfff-ffffffffffff")
    reciente_id = InviteLinkId("00000000-0000-4000-8000-000000000001")
    for link_id, minutos in ((viejo_id, 0), (reciente_id, 5)):
        enlace = await repo.add_unless_one_is_live(
            InviteLink(link_id, COMP, torneo, ana.id, AHORA + timedelta(minutes=minutos))
        )
        enlace.revoke(AHORA + timedelta(minutes=minutos))
        await repo.update(enlace)
    await db_session.commit()

    assert (await repo.last_for_target(COMP, torneo)).id == reciente_id


async def test_last_for_target_has_its_index(db_session):
    """Given la tabla / When se miran sus índices / Then (target_kind, target_id, created_at)."""
    definicion = (
        await db_session.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = :n"),
            {"n": "ix_invite_links_target_created_at"},
        )
    ).scalar_one()

    assert "(target_kind, target_id, created_at)" in definicion
