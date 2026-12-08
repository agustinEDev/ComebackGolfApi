"""
Anti acoso de las partidas rápidas en la cola de avisos (API #146, decisión 3 del dueño).

Como mucho una ALERT por (destinatario, partida, motivo) cada 24 h para «reabierta» y
«terminada»; las demás, solo el número (BADGE). La solicitud de amistad sigue igual (Q27).

| Caso | Situación                                              | Resultado                  |
|------|--------------------------------------------------------|----------------------------|
| A10  | «reabierta» de la misma partida a las 0, 5 y 25 h      | ALERT, BADGE, ALERT        |
| A10  | «terminada» de la misma partida tras una «reabierta»   | ALERT (otro motivo)        |
| A10  | «terminada» otra vez en las 24 h                       | BADGE                      |
| A10  | «reabierta» de otra partida                            | ALERT                      |
| A10  | dos iguales en la misma llamada                        | una ALERT y un BADGE       |
"""

from datetime import timedelta

import pytest
from sqlalchemy import text

from src.modules.user.domain.value_objects.aviso_push import AvisoPush, PushReason
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.sqlalchemy.push_outbox_repository import (
    SQLAlchemyPushOutboxRepository,
)
from tests.ayudas_de_la_cola import con_reloj
from tests.integration.modules.user.infrastructure.persistence.sqlalchemy.test_push_outbox_repository import (
    AHORA,
    _cuenta,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

REABIERTA = PushReason.QUICK_MATCH_REOPENED
TERMINADA = PushReason.QUICK_MATCH_FINISHED


def _aviso(user, motivo, partida: str, actor: UserId | None = None) -> AvisoPush:
    return AvisoPush.alerta(
        user.id, motivo, {"quick_match_id": partida, "course_name": "Meis"}, actor_id=actor
    )


async def _tipos(db_session) -> list[str]:
    filas = await db_session.execute(
        text("select kind from push_outbox order by created_at, kind desc")
    )
    return list(filas.scalars().all())


async def test_a10_one_reopened_alert_per_match_and_day(db_session):
    ana = await _cuenta(db_session, "a10a@example.com", "e1" * 32)
    luis = await _cuenta(db_session, "a10l@example.com")
    repo = SQLAlchemyPushOutboxRepository(db_session)

    for horas in (0, 5, 25):
        await con_reloj(repo, AHORA + timedelta(hours=horas)).encola(
            [_aviso(ana, REABIERTA, "m1", luis.id)]
        )

    assert await _tipos(db_session) == ["ALERT", "BADGE", "ALERT"]


async def test_a10_the_key_is_recipient_match_and_reason(db_session):
    ana = await _cuenta(db_session, "a10b@example.com", "e2" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)

    await con_reloj(repo, AHORA).encola([_aviso(ana, REABIERTA, "m1")])
    # Otro motivo, la misma partida: suena
    await con_reloj(repo, AHORA + timedelta(hours=1)).encola([_aviso(ana, TERMINADA, "m1")])
    # La misma terminada otra vez: solo el número
    await con_reloj(repo, AHORA + timedelta(hours=2)).encola([_aviso(ana, TERMINADA, "m1")])
    # Otra partida: suena
    await con_reloj(repo, AHORA + timedelta(hours=3)).encola([_aviso(ana, REABIERTA, "m2")])

    assert await _tipos(db_session) == ["ALERT", "ALERT", "BADGE", "ALERT"]


async def test_a10_two_alike_in_one_call(db_session):
    ana = await _cuenta(db_session, "a10c@example.com", "e3" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)

    await con_reloj(repo, AHORA).encola(
        [_aviso(ana, TERMINADA, "m1"), _aviso(ana, TERMINADA, "m1")]
    )

    assert sorted(await _tipos(db_session)) == ["ALERT", "BADGE"]


async def test_a10_other_recipients_are_not_held_back(db_session):
    ana = await _cuenta(db_session, "a10d@example.com", "e4" * 32)
    bea = await _cuenta(db_session, "a10e@example.com", "e5" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)

    await con_reloj(repo, AHORA).encola([_aviso(ana, REABIERTA, "m1")])
    await con_reloj(repo, AHORA + timedelta(hours=1)).encola([_aviso(bea, REABIERTA, "m1")])

    assert await _tipos(db_session) == ["ALERT", "ALERT"]


async def test_a10_the_day_also_counts_from_when_it_was_sent(db_session):
    """
    CodeRabbit: una alerta encolada a las 23:00 que salió a las 08:00 (horas de silencio)
    cuenta las 24 h también desde que salió: otra a las 25 h de encolarla, pero a 15 h de
    sonar, solo mueve el número.
    """
    ana = await _cuenta(db_session, "a10f@example.com", "e6" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)
    await con_reloj(repo, AHORA).encola([_aviso(ana, REABIERTA, "m1")])
    await db_session.execute(
        text("update push_outbox set status = 'SENT', finished_at = :salio"),
        {"salio": AHORA + timedelta(hours=10)},
    )

    await con_reloj(repo, AHORA + timedelta(hours=25)).encola([_aviso(ana, REABIERTA, "m1")])
    await con_reloj(repo, AHORA + timedelta(hours=35)).encola([_aviso(ana, REABIERTA, "m1")])

    assert await _tipos(db_session) == ["ALERT", "BADGE", "ALERT"]
