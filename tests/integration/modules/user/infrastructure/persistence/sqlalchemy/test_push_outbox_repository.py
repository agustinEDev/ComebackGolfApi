"""
La cola de avisos al móvil contra PostgreSQL (ADR-063, tabla del dueño del 4 dic 2026).

| Caso | Situación                                              | Resultado                       |
|------|--------------------------------------------------------|---------------------------------|
| Q1   | encolar para quien tiene token y quien no              | solo entra el que tiene         |
| Q2   | el token está en un dispositivo revocado               | no entra                        |
| Q3   | lo causa alguien bloqueado (en cualquier sentido)       | no entra                        |
| Q4   | un número que ya espera sin reclamar                    | no se repite                    |
| Q5   | lo que causa el aviso se deshace (rollback)            | el aviso tampoco queda          |
| Q6   | dos vueltas reclaman a la vez                          | ninguna fila en las dos         |
| Q7   | devolver con otra reclamación (el plazo se pasó)       | no toca la fila                 |
| Q8   | el último enviado de un grupo                          | su hora                         |
| Q9   | purgar                                                 | solo terminados hace > 7 días   |
| Q10  | borrar la cuenta                                       | sus avisos caen en cascada      |
| Q11  | Actividad publica el mismo evento dos veces             | solo entra (y avisa) la primera |
| Q12  | el envío de verdad con un proveedor falso              | enviado; el token malo, fuera   |
"""

import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.social.domain.entities.activity_event import ActivityEvent
from src.modules.social.domain.entities.friendship import Friendship
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.social.domain.value_objects.friendship_id import FriendshipId
from src.modules.social.infrastructure.persistence.sqlalchemy.activity_event_repository import (
    SQLAlchemyActivityEventRepository,
)
from src.modules.social.infrastructure.persistence.sqlalchemy.friendship_repository import (
    SQLAlchemyFriendshipRepository,
)
from src.modules.user.application.ports.push_sender_port import ResultadoDelEnvio
from src.modules.user.application.services.envia_los_avisos import EnviaLosAvisos
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_device import UserDevice
from src.modules.user.domain.value_objects.aviso_push import AvisoPush, PushReason
from src.modules.user.domain.value_objects.device_fingerprint import DeviceFingerprint
from src.modules.user.domain.value_objects.push_token import PushPlatform, PushToken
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
from src.modules.user.infrastructure.persistence.sqlalchemy.user_repository import (
    SQLAlchemyUserRepository,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

AHORA = datetime(2026, 12, 4, 11, 0)
TORNEO = {"competition_id": "c-1", "competition_name": "Copa"}


async def _cuenta(db_session, email: str, token: str | None = None) -> User:
    user = User.create(
        first_name="Ana", last_name="Lopez", email_str=email, plain_password="ValidPassword123!"
    )
    await SQLAlchemyUserRepository(db_session).save(user)
    await db_session.flush()
    if token:
        device = UserDevice.create(
            user.id, DeviceFingerprint.create(f"Mozilla/5.0 ({email}) Mobile", "1.2.3.4")
        )
        await SQLAlchemyUserDeviceRepository(db_session).save(device)
        await db_session.flush()
        await SQLAlchemyPushTokenRepository(db_session).save_for_device(
            device.id, PushToken.crear("IOS", token, None), AHORA
        )
    return user


async def _filas(db_session, donde: str = "true") -> int:
    return (
        await db_session.execute(text(f"select count(*) from push_outbox where {donde}"))
    ).scalar_one()


async def test_q1_only_users_with_a_token_get_rows(db_session):
    """Q1. Given Ana con token y Luis sin / When se encola para los dos / Then solo Ana."""
    ana = await _cuenta(db_session, "q1a@example.com", "aa" * 32)
    luis = await _cuenta(db_session, "q1l@example.com")
    repo = SQLAlchemyPushOutboxRepository(db_session)

    entraron = await repo.encola(
        [
            AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO),
            AvisoPush.alerta(luis.id, PushReason.ENROLLMENT_APPROVED, TORNEO),
        ],
        AHORA,
    )

    assert entraron == 1
    assert await _filas(db_session) == 1
    fila = (await db_session.execute(text("select user_id, params from push_outbox"))).one()
    assert (fila.user_id.strip(), fila.params) == (str(ana.id.value), TORNEO)


async def test_q2_token_of_a_revoked_device_does_not_count(db_session):
    """Q2. Given el único token de Ana en un dispositivo revocado / When se encola / Then nada."""
    ana = await _cuenta(db_session, "q2@example.com", "bb" * 32)
    await db_session.execute(text("update user_devices set is_active = false"))

    assert await SQLAlchemyPushOutboxRepository(db_session).encola([AvisoPush.numero(ana.id)]) == 0


@pytest.mark.parametrize("quien_bloquea", ["destinatario", "actor"])
async def test_q3_blocked_actor_queues_nothing(db_session, quien_bloquea):
    """
    Q3. Given Ana y Luis con un bloqueo (de cualquiera de los dos)
    When: Se encola una solicitud de Luis para Ana y un número de Eva para Ana
    Then: Solo el de Eva entra
    """
    ana = await _cuenta(db_session, "q3a@example.com", "cc" * 32)
    luis = await _cuenta(db_session, "q3l@example.com")
    eva = await _cuenta(db_session, "q3e@example.com")
    bloqueador, bloqueado = (ana, luis) if quien_bloquea == "destinatario" else (luis, ana)
    await SQLAlchemyFriendshipRepository(db_session).add(
        Friendship.create_blocked(FriendshipId.generate(), bloqueador.id, bloqueado.id)
    )
    await db_session.flush()

    entraron = await SQLAlchemyPushOutboxRepository(db_session).encola(
        [
            AvisoPush.alerta(ana.id, PushReason.FRIEND_REQUEST, actor_id=luis.id),
            AvisoPush.numero(ana.id, actor_id=eva.id),
        ]
    )

    assert entraron == 1
    assert await _filas(db_session, "kind = 'BADGE'") == 1


async def test_q4_waiting_badge_is_not_repeated_but_a_claimed_one_is(db_session):
    """
    Q4. Given un número de Ana en la cola
    When: Se encola otro; luego se reclama y se encola un tercero
    Then: El segundo no entra; el tercero sí (el reclamado ya está saliendo)
    """
    ana = await _cuenta(db_session, "q4@example.com", "dd" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)

    assert await repo.encola([AvisoPush.numero(ana.id)], AHORA) == 1
    assert await repo.encola([AvisoPush.numero(ana.id), AvisoPush.numero(ana.id)], AHORA) == 0
    await repo.reclama(AHORA, AHORA + timedelta(minutes=2), 10)
    assert await repo.encola([AvisoPush.numero(ana.id)], AHORA) == 1


async def test_q5_rolled_back_cause_leaves_no_row(db_session):
    """
    Q5. Given una transacción que guarda algo y encola su aviso
    When: Se deshace
    Then: No queda ni lo uno ni el aviso
    """
    ana = await _cuenta(db_session, "q5@example.com", "ee" * 32)
    await db_session.commit()

    async with AsyncSession(db_session.bind) as causa:
        await causa.execute(
            text("update users set first_name = 'Otra' where id = :id"), {"id": str(ana.id.value)}
        )
        await SQLAlchemyPushOutboxRepository(causa).encola([AvisoPush.numero(ana.id)])
        await causa.rollback()

    assert await _filas(db_session) == 0


async def test_q6_two_rounds_claiming_at_once_never_share_a_row(db_session):
    """
    Q6. Given 20 avisos pendientes
    When: Dos vueltas reclaman a la vez desde dos conexiones (SKIP LOCKED)
    Then: Entre las dos, los 20, ninguno repetido
    """
    usuarios = [
        await _cuenta(db_session, f"q6-{i}@example.com", f"{i:02d}" * 32) for i in range(20)
    ]
    await SQLAlchemyPushOutboxRepository(db_session).encola(
        [AvisoPush.numero(u.id) for u in usuarios], AHORA
    )
    await db_session.commit()

    async def reclama():
        async with AsyncSession(db_session.bind) as sesion:
            _, avisos = await SQLAlchemyPushOutboxRepository(sesion).reclama(
                AHORA, AHORA + timedelta(minutes=2), 15
            )
            await asyncio.sleep(0.2)
            await sesion.commit()
            return {a.id for a in avisos}

    unas, otras = await asyncio.gather(reclama(), reclama())

    assert not unas & otras
    assert len(unas | otras) == 20


async def test_q7_giving_back_under_another_lease_does_not_touch_the_row(db_session):
    """
    Q7. Given un aviso reclamado, cuyo plazo se pasó y otra vuelta volvió a reclamar
    When: La primera vuelta lo devuelve como enviado
    Then: No cambia; la segunda sí puede
    """
    ana = await _cuenta(db_session, "q7@example.com", "ff" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)
    await repo.encola([AvisoPush.numero(ana.id)], AHORA)
    primera, (aviso,) = await repo.reclama(AHORA, AHORA + timedelta(minutes=2), 10)
    despues = AHORA + timedelta(minutes=3)
    segunda, (otra_vez,) = await repo.reclama(despues, despues + timedelta(minutes=2), 10)

    aviso.enviado(despues)
    assert await repo.devuelve([aviso], primera) == 0
    assert await _filas(db_session, "status = 'PENDING'") == 1
    otra_vez.enviado(despues)
    assert await repo.devuelve([otra_vez], segunda) == 1
    assert await _filas(db_session, "status = 'SENT' and lease_id is null") == 1


async def test_q8_last_sent_of_a_group(db_session):
    """Q8. Given un «se ha apuntado» enviado / When se pregunta por su grupo / Then su hora."""
    ana = await _cuenta(db_session, "q8@example.com", "a1" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)
    await repo.encola([AvisoPush.alerta(ana.id, PushReason.PLAYER_JOINED, TORNEO)], AHORA)
    lease, (aviso,) = await repo.reclama(AHORA, AHORA + timedelta(minutes=2), 10)
    aviso.enviado(AHORA)
    await repo.devuelve([aviso], lease)

    ultimos = await repo.enviados_desde(
        [(ana.id, "PLAYER_JOINED:c-1")], AHORA - timedelta(minutes=10)
    )

    assert ultimos == {(ana.id, "PLAYER_JOINED:c-1"): AHORA}


async def test_q9_purge_removes_only_finished_rows_older_than_the_limit(db_session):
    """Q9. Given enviados hace 8 y 6 días y uno pendiente / When se purga a 7 / Then solo el de 8."""
    ana = await _cuenta(db_session, "q9@example.com", "a2" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)
    await repo.encola(
        [
            AvisoPush.alerta(ana.id, PushReason.ENROLLMENTS_CLOSED),
            AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED),
            AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_REJECTED),
        ],
        AHORA,
    )
    lease, avisos = await repo.reclama(AHORA, AHORA + timedelta(minutes=2), 10)
    avisos[0].enviado(AHORA - timedelta(days=8))
    avisos[1].descartado(AHORA - timedelta(days=6))
    await repo.devuelve(avisos, lease)

    assert await repo.purga(AHORA - timedelta(days=7)) == 1
    assert await _filas(db_session) == 2


async def test_q10_deleting_the_account_cascades(db_session):
    """Q10. Given avisos de Ana / When se borra su cuenta / Then sus avisos se van."""
    ana = await _cuenta(db_session, "q10@example.com", "a3" * 32)
    await SQLAlchemyPushOutboxRepository(db_session).encola([AvisoPush.numero(ana.id)])
    await db_session.execute(text("delete from user_devices"))

    await db_session.execute(text("delete from users where id = :id"), {"id": str(ana.id.value)})

    assert await _filas(db_session) == 0


async def test_q11_same_activity_event_twice_is_inserted_once(db_session):
    """
    Q11. Given un aviso de Actividad publicado
    When: Se publica otra vez (la clave única lo salta)
    Then: add_many devuelve el evento la primera vez y nada la segunda
    """
    ana = await _cuenta(db_session, "q11@example.com")
    repo = SQLAlchemyActivityEventRepository(db_session)

    def _evento():
        return ActivityEvent.create(
            user_id=ana.id,
            type=ActivityEventType.ENROLLMENT_APPROVED,
            occurred_at=AHORA,
            source_match_id="c-1",
            payload=TORNEO,
        )

    primero = _evento()
    assert await repo.add_many([primero]) == [primero]
    assert await repo.add_many([_evento()]) == []


async def test_q12_real_pass_sends_and_removes_the_gone_device(db_session):
    """
    Q12. Given una alerta para Ana, con un dispositivo bueno y otro que ya no vale
    When: Pasa la vuelta del envío con un proveedor falso
    Then: Enviado; el token malo, fuera; el bueno sigue
    """
    ana = await _cuenta(db_session, "q12@example.com", "b1" * 32)
    otro = UserDevice.create(
        ana.id, DeviceFingerprint.create("Mozilla/5.0 (otro) Mobile", "1.2.3.4")
    )
    await SQLAlchemyUserDeviceRepository(db_session).save(otro)
    await db_session.flush()
    await SQLAlchemyPushTokenRepository(db_session).save_for_device(
        otro.id, PushToken.crear("IOS", "b2" * 32, None), AHORA
    )
    await SQLAlchemyPushOutboxRepository(db_session).encola(
        [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)], AHORA
    )
    await db_session.commit()

    class Sender:
        def acepta(self, plataforma):
            return plataforma is PushPlatform.IOS

        async def envia(self, token, mensaje):
            return (
                ResultadoDelEnvio.INVALID_DEVICE
                if token.value == "b2" * 32
                else ResultadoDelEnvio.SENT
            )

    class Numero:
        async def de(self, user_id):
            return 1

    envio = EnviaLosAvisos(
        SQLAlchemyUnitOfWork(db_session), Sender(), Numero(), reloj=lambda: AHORA
    )
    lease, avisos = await envio.reclama()
    await envio.procesa(lease, avisos)

    assert await _filas(db_session, "status = 'SENT'") == 1
    tokens = await SQLAlchemyPushTokenRepository(db_session).find_for_user(ana.id)
    assert [t.value for t in tokens] == ["b1" * 32]
