"""
La cola de avisos sin clave ajena a `users`, en Postgres (ADR-063, decisión del dueño del
5 dic 2026).

- Una causa que bloquea su invitación y luego encola, a la vez que se borra la cuenta del
  invitado (que bloquea la cuenta y luego borra sus invitaciones, ADR-059): con la clave
  ajena se esperaban en cruz (40P01). Ahora los dos terminan.
- Anonimizar la cuenta borra sus filas de la cola.
- Una fila de una cuenta que ya no tiene tokens nunca se envía: se descarta y la purga se
  la lleva.
"""

import asyncio
from datetime import datetime, timedelta
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.config.dependencies.comun import get_anonimiza_la_cuenta
from src.modules.user.application.ports.push_sender_port import Entrega, ResultadoDelEnvio
from src.modules.user.application.services.envia_los_avisos import EnviaLosAvisos
from src.modules.user.domain.entities.user_device import UserDevice
from src.modules.user.domain.value_objects.aviso_push import AvisoPush
from src.modules.user.domain.value_objects.device_fingerprint import DeviceFingerprint
from src.modules.user.domain.value_objects.push_token import PushPlatform, PushToken
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.sqlalchemy.datos_personales_de_usuario import (
    SQLAlchemyColaDeAvisosDeLaCuenta,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.push_outbox_repository import (
    SQLAlchemyPushOutboxRepository,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.push_token_repository import (
    SQLAlchemyPushTokenRepository,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.unit_of_work import (
    SQLAlchemyUnitOfWork,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.user_device_repository import (
    SQLAlchemyUserDeviceRepository,
)
from tests.ayudas_de_la_cola import con_reloj
from tests.integration.modules.competition.infrastructure.persistence.sqlalchemy.test_competition_find_by_id_for_update import (
    _competicion_con_campo,
)
from tests.integration.modules.competition.infrastructure.persistence.sqlalchemy.test_envelope_repository import (  # noqa: F401
    jugadores,
)
from tests.integration.modules.competition.infrastructure.persistence.sqlalchemy.test_match_repository_for_update import (  # noqa: F401
    creator_id,
    golf_course_id,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

AHORA = datetime(2026, 12, 5, 11, 0)


async def _con_token(db_session, user_id: UserId, token: str) -> None:
    dispositivo = UserDevice.create(
        user_id, DeviceFingerprint.create(f"Mozilla/5.0 ({token[:6]}) Mobile", "1.2.3.4")
    )
    await SQLAlchemyUserDeviceRepository(db_session).save(dispositivo)
    await db_session.flush()
    await SQLAlchemyPushTokenRepository(db_session).save_for_device(
        dispositivo.id, PushToken.crear("IOS", token, None), AHORA
    )


async def _filas(db_session, user_id: UserId) -> int:
    return (
        await db_session.execute(
            text("SELECT count(*) FROM push_outbox WHERE user_id = :u"),
            {"u": str(user_id.value)},
        )
    ).scalar_one()


async def _invitacion(db_session, competicion, organizador: UserId, invitado: UserId) -> str:
    invitacion = str(uuid4())
    await db_session.execute(
        text(
            "INSERT INTO invitations (id, competition_id, inviter_id, invitee_email, "
            "invitee_user_id, status, expires_at, created_at, updated_at, sent_by_email)"
            " VALUES (:i, :c, :o, 'invitado@example.com', :u, 'PENDING',"
            " now() + interval '7 days', now(), now(), false)"
        ),
        {
            "i": invitacion,
            "c": str(competicion.id.value),
            "o": str(organizador.value),
            "u": str(invitado.value),
        },
    )
    return invitacion


async def test_encolar_y_borrar_la_cuenta_a_la_vez_no_se_esperan_en_cruz(
    db_session,
    creator_id,  # noqa: F811
    golf_course_id,  # noqa: F811
    jugadores,  # noqa: F811
):
    """
    Given: Una invitación pendiente al jugador, que tiene token y un BADGE esperando
    When: A la vez, una causa bloquea la invitación y encola su BADGE (se junta con el que
          espera), y su cuenta se borra con los borradores en el orden de producción
          (usuarios, social, competición y, al final, la cola)
    Then: Los dos terminan, sin 40P01, y no le queda nada en la cola
    """
    yo = jugadores[0]
    competicion = await _competicion_con_campo(db_session, creator_id, golf_course_id)
    invitacion = await _invitacion(db_session, competicion, creator_id, yo)
    await _con_token(db_session, yo, "c1" * 32)
    await SQLAlchemyPushOutboxRepository(db_session).encola([AvisoPush.numero(yo)])
    await db_session.commit()
    sesiones = async_sessionmaker(db_session.bind, class_=AsyncSession, expire_on_commit=False)
    invitacion_bloqueada, cuenta_bloqueada = asyncio.Event(), asyncio.Event()

    async def la_causa():
        """Como retirar la invitación: la bloquea y, al final, encola."""
        async with sesiones() as sesion:
            await sesion.execute(
                text("SELECT id FROM invitations WHERE id = :i FOR UPDATE"), {"i": invitacion}
            )
            invitacion_bloqueada.set()
            await cuenta_bloqueada.wait()
            # El borrado ya espera por la invitación: encolar no debe esperar por la cuenta
            await asyncio.sleep(0.3)
            await SQLAlchemyPushOutboxRepository(sesion).encola([AvisoPush.numero(yo)])
            await sesion.commit()

    async def el_borrado():
        """Como borrar la cuenta: la bloquea y luego borra sus datos (ADR-059)."""
        await invitacion_bloqueada.wait()
        async with sesiones() as sesion:
            await sesion.execute(
                text("SELECT id FROM users WHERE id = :u FOR UPDATE"), {"u": str(yo.value)}
            )
            cuenta_bloqueada.set()
            anonimiza = get_anonimiza_la_cuenta(actividad=MagicMock(), session=sesion)
            for borrador in anonimiza._borradores:
                await borrador.borra_los_de(yo)
            await sesion.commit()

    await asyncio.wait_for(asyncio.gather(la_causa(), el_borrado()), timeout=20)

    assert await _filas(db_session, yo) == 0


async def test_anonimizar_la_cuenta_borra_su_cola(db_session, jugadores):  # noqa: F811
    """Given avisos de dos jugadores / When se borran los datos de uno / Then solo los suyos."""
    yo, otro = jugadores[0], jugadores[1]
    await _con_token(db_session, yo, "c2" * 32)
    await _con_token(db_session, otro, "c3" * 32)
    await SQLAlchemyPushOutboxRepository(db_session).encola(
        [AvisoPush.numero(yo), AvisoPush.numero(otro)]
    )

    borradas = await SQLAlchemyColaDeAvisosDeLaCuenta(db_session).borra_los_de(yo)

    assert borradas["push_outbox"] == 1
    assert await _filas(db_session, yo) == 0
    assert await _filas(db_session, otro) == 1


async def test_la_fila_de_una_cuenta_sin_tokens_nunca_sale_y_se_purga(
    db_session,
    jugadores,  # noqa: F811
):
    """
    Given: Un BADGE en la cola de una cuenta que después se quedó sin tokens (borrada)
    When: Pasa el envío y, una semana después, la purga
    Then: No se envía nada (descartado) y la purga se lo lleva
    """
    yo = jugadores[0]
    await _con_token(db_session, yo, "c4" * 32)
    await con_reloj(SQLAlchemyPushOutboxRepository(db_session), AHORA).encola(
        [AvisoPush.numero(yo)]
    )
    await db_session.execute(
        text("DELETE FROM user_devices WHERE user_id = :u"), {"u": str(yo.value)}
    )
    await db_session.commit()
    enviados: list = []

    class Sender:
        def acepta(self, plataforma):
            return plataforma is PushPlatform.IOS

        async def envia(self, token, mensaje):
            enviados.append(token)
            return Entrega(ResultadoDelEnvio.SENT)

    class Numero:
        async def de(self, user_id):
            return 1

    envio = EnviaLosAvisos(
        SQLAlchemyUnitOfWork(db_session), Sender(), Numero(), reloj=lambda: AHORA
    )
    lease, avisos = await envio.reclama()
    await envio.procesa(lease, avisos)

    assert enviados == []
    assert (
        await db_session.execute(
            text("SELECT status FROM push_outbox WHERE user_id = :u"), {"u": str(yo.value)}
        )
    ).scalar_one() == "DROPPED"
    assert await SQLAlchemyPushOutboxRepository(db_session).purga(AHORA + timedelta(days=8)) == 1
    assert await _filas(db_session, yo) == 0
