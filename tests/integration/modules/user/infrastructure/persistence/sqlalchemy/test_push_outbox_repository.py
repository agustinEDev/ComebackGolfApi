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
from src.modules.social.infrastructure.adapters.causas_de_los_avisos_adapter import (
    SQLAlchemyCausasDeLosAvisos,
)
from src.modules.social.infrastructure.persistence.sqlalchemy.activity_event_repository import (
    SQLAlchemyActivityEventRepository,
)
from src.modules.social.infrastructure.persistence.sqlalchemy.friendship_repository import (
    SQLAlchemyFriendshipRepository,
)
from src.modules.user.application.ports.push_sender_port import Entrega, ResultadoDelEnvio
from src.modules.user.application.services.envia_los_avisos import EnviaLosAvisos
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_device import UserDevice
from src.modules.user.domain.value_objects.aviso_push import AvisoPush, PushReason
from src.modules.user.domain.value_objects.device_fingerprint import DeviceFingerprint
from src.modules.user.domain.value_objects.push_token import PushPlatform, PushToken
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
from src.modules.user.infrastructure.persistence.sqlalchemy.user_repository import (
    SQLAlchemyUserRepository,
)
from tests.ayudas_de_la_cola import con_reloj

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

    entraron = await con_reloj(repo, AHORA).encola(
        [
            AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO),
            AvisoPush.alerta(luis.id, PushReason.ENROLLMENT_APPROVED, TORNEO),
        ]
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

    # Los bloqueos los dice el módulo social, como en producción
    repo = SQLAlchemyPushOutboxRepository(db_session, SQLAlchemyCausasDeLosAvisos(db_session))
    entraron = await repo.encola(
        [
            AvisoPush.alerta(ana.id, PushReason.FRIEND_REQUEST, actor_id=luis.id),
            AvisoPush.alerta(ana.id, PushReason.PLAYER_JOINED, TORNEO, actor_id=eva.id),
        ]
    )

    assert entraron == 1
    assert await _filas(db_session, "actor_id is not null") == 1


async def test_q4_a_waiting_badge_absorbs_the_new_one_and_stays_locked_until_commit(
    db_session,
):
    """
    Q4. Given un número de Ana confirmado en la cola, y una causa nueva que encola otro
        sin confirmar todavía
    When: Una vuelta reclama mientras tanto, y luego la causa confirma
    Then: El nuevo se junta en el que espera (uno por usuario) y lo deja bloqueado: la
          vuelta no lo reclama (SKIP LOCKED) hasta que la causa confirma, así que nunca
          calcula el número sin ella. Tras confirmar, uno pendiente
    """
    ana = await _cuenta(db_session, "q4@example.com", "dd" * 32)
    await con_reloj(SQLAlchemyPushOutboxRepository(db_session), AHORA).encola(
        [AvisoPush.numero(ana.id)]
    )
    await db_session.commit()

    async with AsyncSession(db_session.bind) as causa, AsyncSession(db_session.bind) as envio:
        await con_reloj(SQLAlchemyPushOutboxRepository(causa), AHORA).encola(
            [AvisoPush.numero(ana.id)]
        )
        _, reclamados = await SQLAlchemyPushOutboxRepository(envio).reclama(
            AHORA, AHORA + timedelta(minutes=3), 10
        )
        await envio.commit()
        await causa.commit()

    assert reclamados == []
    assert await _filas(db_session, "status = 'PENDING' and lease_id is null") == 1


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
    Q6. Given 20 avisos pendientes, uno por usuario
    When: Dos vueltas reclaman a la vez desde dos conexiones (SKIP LOCKED), y luego una
          tercera
    Then: Ninguna fila en dos vueltas, y entre las tres, las 20. (En producción el candado
          de la tarea ya pone las reclamaciones en fila)
    """
    usuarios = [
        await _cuenta(db_session, f"q6-{i}@example.com", f"{i:02d}" * 32) for i in range(20)
    ]
    await con_reloj(SQLAlchemyPushOutboxRepository(db_session), AHORA).encola(
        [AvisoPush.numero(u.id) for u in usuarios]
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
    resto = await reclama()

    assert not unas & otras and not (unas | otras) & resto
    assert len(unas | otras | resto) == 20


async def test_q7_giving_back_under_another_lease_does_not_touch_the_row(db_session):
    """
    Q7. Given un aviso reclamado, cuyo plazo se pasó y otra vuelta volvió a reclamar
    When: La primera vuelta lo devuelve como enviado
    Then: No cambia; la segunda sí puede
    """
    ana = await _cuenta(db_session, "q7@example.com", "ff" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)
    await con_reloj(repo, AHORA).encola([AvisoPush.numero(ana.id)])
    primera, (aviso,) = await repo.reclama(AHORA, AHORA + timedelta(minutes=2), 10)
    # El plazo se pasa en el reloj de la base de datos (el que manda)
    await db_session.execute(
        text("update push_outbox set leased_until = leased_until - interval '1 hour'")
    )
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
    await con_reloj(repo, AHORA).encola(
        [AvisoPush.alerta(ana.id, PushReason.PLAYER_JOINED, TORNEO)]
    )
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
    await con_reloj(repo, AHORA).encola(
        [
            AvisoPush.alerta(ana.id, PushReason.ENROLLMENTS_CLOSED),
            AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED),
            AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_REJECTED),
        ]
    )
    lease, avisos = await repo.reclama(AHORA, AHORA + timedelta(minutes=2), 10)
    avisos[0].enviado(AHORA - timedelta(days=8))
    avisos[1].descartado(AHORA - timedelta(days=6))
    await repo.devuelve(avisos, lease)

    assert await repo.purga(AHORA - timedelta(days=7)) == 1
    assert await _filas(db_session) == 2


async def test_q10_anonymising_the_account_takes_its_rows(db_session):
    """
    Q10. Given avisos de Ana / When se anonimiza su cuenta / Then sus avisos se van (sin
    clave ajena: los borra el borrador de datos, ADR-063)
    """
    ana = await _cuenta(db_session, "q10@example.com", "a3" * 32)
    await SQLAlchemyPushOutboxRepository(db_session).encola([AvisoPush.numero(ana.id)])

    await SQLAlchemyColaDeAvisosDeLaCuenta(db_session).borra_los_de(ana.id)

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
    await con_reloj(SQLAlchemyPushOutboxRepository(db_session), AHORA).encola(
        [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
    )
    await db_session.commit()

    class Sender:
        def acepta(self, plataforma):
            return plataforma is PushPlatform.IOS

        async def envia(self, token, mensaje):
            return Entrega(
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


async def test_q14_last_badge_per_device_and_reset_when_the_token_is_saved(db_session):
    """
    Q14. Given el número 4 apuntado en el dispositivo de Ana
    When: Se lee, y luego la app vuelve a guardar el token
    Then: Se lee 4; tras guardar, ya no (el dispositivo vuelve a recibirlo)
    """
    ana = await _cuenta(db_session, "q14@example.com", "c1" * 32)
    tokens = SQLAlchemyPushTokenRepository(db_session)
    await tokens.set_last_badge("c1" * 32, 4)
    assert await tokens.last_badges(ana.id) == {"c1" * 32: 4}

    (dispositivo,) = (await db_session.execute(text("select device_id from push_tokens"))).all()
    from src.modules.user.domain.value_objects.user_device_id import UserDeviceId

    await tokens.save_for_device(
        UserDeviceId(dispositivo[0]), PushToken.crear("IOS", "c1" * 32, None), AHORA
    )

    assert await tokens.last_badges(ana.id) == {}


async def test_q15_quiet_hold_survives_giving_back_and_claiming(db_session):
    """Q15. Given un aviso aplazado por el silencio / When se devuelve y se reclama / Then lo recuerda."""
    ana = await _cuenta(db_session, "q15@example.com", "c2" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)
    await con_reloj(repo, AHORA).encola(
        [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
    )
    lease, (aviso,) = await repo.reclama(AHORA, AHORA + timedelta(minutes=2), 10)
    aviso.aplazado_por_silencio(AHORA + timedelta(hours=1))
    await repo.devuelve([aviso], lease)

    _, (otra_vez,) = await repo.reclama(AHORA + timedelta(hours=1), AHORA + timedelta(hours=2), 10)

    assert otra_vez.quiet_held is True


async def test_q16_a_pass_whose_lease_was_taken_over_saves_nothing(db_session):
    """
    Q16. Given una vuelta que reclamó un aviso, se retrasó más que su plazo y otra vuelta
         lo reclamó después
    When: La primera termina
    Then: No guarda nada: el aviso sigue siendo de la segunda, pendiente
    """
    ana = await _cuenta(db_session, "q16@example.com", "c3" * 32)
    await con_reloj(SQLAlchemyPushOutboxRepository(db_session), AHORA).encola(
        [AvisoPush.numero(ana.id)]
    )
    await db_session.commit()

    class Sender:
        def acepta(self, plataforma):
            return True

        async def envia(self, token, mensaje):
            return Entrega(ResultadoDelEnvio.SENT)

    class Numero:
        async def de(self, user_id):
            return 1

    def envio(sesion, cuando):
        return EnviaLosAvisos(
            SQLAlchemyUnitOfWork(sesion), Sender(), Numero(), reloj=lambda: cuando
        )

    async with AsyncSession(db_session.bind) as una, AsyncSession(db_session.bind) as otra:
        primera = envio(una, AHORA)
        lease, avisos = await primera.reclama()
        await una.commit()
        # El plazo de la primera se pasa en el reloj de la base de datos
        await otra.execute(
            text("update push_outbox set leased_until = leased_until - interval '1 hour'")
        )
        despues = AHORA + timedelta(minutes=4)
        segunda_lease, _ = await envio(otra, despues).reclama()
        await otra.commit()
        await primera.procesa(lease, avisos)

    fila = (await db_session.execute(text("select status, lease_id from push_outbox"))).one()
    assert (fila.status, fila.lease_id) == ("PENDING", segunda_lease)


async def test_q17_a_failing_purge_does_not_break_the_claim(db_session, monkeypatch):
    """
    Q17. Given una purga que revienta en la base de datos
    When: Pasa la vuelta de la tarea (purga y reclama en la misma sesión)
    Then: Reclama igual: la purga fallida no deja la sesión inservible
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from src.config import envio_de_avisos as tarea
    from src.config.envio_de_avisos import EnvioDeAvisos

    ana = await _cuenta(db_session, "q17@example.com", "c4" * 32)
    await con_reloj(SQLAlchemyPushOutboxRepository(db_session), AHORA).encola(
        [AvisoPush.numero(ana.id)]
    )
    await db_session.commit()

    async def purga_rota(self, antes):
        await self._session.execute(text("select * from tabla_que_no_existe"))

    monkeypatch.setattr(SQLAlchemyPushOutboxRepository, "purga", purga_rota)

    class Sender:
        def acepta(self, plataforma):
            return True

        async def envia(self, token, mensaje):
            return Entrega(ResultadoDelEnvio.SENT)

        async def cierra(self):
            return None

    class Numero:
        async def de(self, user_id):
            return 1

    fabrica = async_sessionmaker(bind=db_session.bind, expire_on_commit=False)
    envio = EnvioDeAvisos(fabrica, Sender(), reloj=lambda: AHORA)
    envio._numero = Numero()
    monkeypatch.setattr(tarea, "con_candado", lambda motor, clave, trabajo: trabajo())

    resumen = await envio.vuelta()

    assert resumen.numeros == 1
    estado = (await db_session.execute(text("select status from push_outbox"))).scalar_one()
    assert estado == "SENT"


async def test_q18_gone_token_is_deleted_only_if_saved_before_apple_said_so(db_session):
    """
    Q18. Given un token guardado a las 12:00 (AHORA)
    When: Apple dice que no vale desde las 11:00, y luego desde las 13:00
    Then: La primera vez no se quita (se guardó después); la segunda, sí
    """
    ana = await _cuenta(db_session, "q18@example.com", "c5" * 32)
    tokens = SQLAlchemyPushTokenRepository(db_session)

    assert await tokens.delete_by_value("c5" * 32, AHORA - timedelta(hours=1)) == 0
    assert await tokens.delete_by_value("c5" * 32, AHORA + timedelta(hours=1)) == 1
    assert await tokens.find_for_user(ana.id) == []


async def test_q19_social_causes_blocks_both_ways_and_live_sources(db_session):
    """
    Q19. Given Ana bloquea a Luis (Luis no la bloqueó), una solicitud de Eva ya aceptada,
         otra de Eva aún pendiente, un evento vivo y uno que no existe
    When: El módulo social dice bloqueos y orígenes
    Then: Bloqueada la pareja (Ana, Luis) en el sentido inverso también; siguen la
          solicitud pendiente y el evento vivo; no la aceptada ni el evento que no está
    """
    from src.modules.user.domain.value_objects.aviso_push import PushSource

    ana = await _cuenta(db_session, "q19a@example.com")
    luis = await _cuenta(db_session, "q19l@example.com")
    eva = await _cuenta(db_session, "q19e@example.com")
    amistades = SQLAlchemyFriendshipRepository(db_session)
    await amistades.add(Friendship.create_blocked(FriendshipId.generate(), ana.id, luis.id))
    aceptada = Friendship.create(
        id=FriendshipId.generate(), requester_id=eva.id, addressee_id=ana.id
    )
    aceptada.accept()
    await amistades.add(aceptada)
    pendiente = Friendship.create(
        id=FriendshipId.generate(), requester_id=eva.id, addressee_id=luis.id
    )
    await amistades.add(pendiente)
    vivo = ActivityEvent.create(
        user_id=ana.id,
        type=ActivityEventType.INVITED_TO_TOURNAMENT,
        occurred_at=AHORA,
        source_match_id="inv-1",
        payload=TORNEO,
    )
    await SQLAlchemyActivityEventRepository(db_session).add_many([vivo])
    await db_session.flush()
    causas = SQLAlchemyCausasDeLosAvisos(db_session)

    bloqueadas = await causas.bloqueadas({(luis.id, ana.id), (ana.id, eva.id)})
    siguen = await causas.siguen(
        {
            (PushSource.FRIEND_REQUEST, str(aceptada.id.value)),
            (PushSource.FRIEND_REQUEST, str(pendiente.id.value)),
            (PushSource.ACTIVITY_EVENT, str(vivo.id)),
            (PushSource.ACTIVITY_EVENT, "00000000-0000-0000-0000-000000000000"),
            (PushSource.ACTIVITY_EVENT, "no-es-un-uuid"),
        }
    )

    assert bloqueadas == {(luis.id, ana.id)}
    assert siguen == {
        (PushSource.FRIEND_REQUEST, str(pendiente.id.value)),
        (PushSource.ACTIVITY_EVENT, str(vivo.id)),
    }


async def test_q20_claim_takes_whole_users_with_alerts_first(db_session):
    """
    Q20. Given tres alertas de Ana y el número de Luis, más antiguo
    When: Se reclama un usuario
    Then: Las tres de Ana (primero quien tiene alertas), con el plazo en el reloj de quien
          reclama
    """
    ana = await _cuenta(db_session, "q20a@example.com", "c7" * 32)
    luis = await _cuenta(db_session, "q20l@example.com", "c8" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)
    await con_reloj(repo, AHORA - timedelta(minutes=5)).encola([AvisoPush.numero(luis.id)])
    alerta = AvisoPush.alerta(ana.id, PushReason.ENROLLMENTS_CLOSED, TORNEO)
    await con_reloj(repo, AHORA - timedelta(minutes=1)).encola([alerta, alerta, alerta])

    _, avisos = await repo.reclama(AHORA, AHORA + timedelta(minutes=3), 1)

    assert [a.user_id for a in avisos] == [ana.id] * 3
    assert all(a.leased_until == AHORA + timedelta(minutes=3) for a in avisos)


async def test_q21_replace_for_competition_returns_only_what_entered(db_session):
    """Q21. Given un logro de torneo publicado / When se vuelve a publicar igual / Then no entra nada."""
    ana = await _cuenta(db_session, "q21@example.com")
    repo = SQLAlchemyActivityEventRepository(db_session)

    def _birdie():
        return ActivityEvent.create(
            user_id=ana.id,
            type=ActivityEventType.BIRDIE,
            occurred_at=AHORA,
            source_match_id="m-1",
            payload={"competition_id": "c-1", "from_tournament": True, "holes": [4]},
        )

    primero = await repo.replace_for_competition("c-1", [ActivityEventType.BIRDIE], [_birdie()])
    segundo = await repo.replace_for_competition("c-1", [ActivityEventType.BIRDIE], [_birdie()])

    assert len(primero) == 1
    assert segundo == []


async def test_q22_three_thousand_recipients_in_one_cause(db_session):
    """
    Q22. Given 3000 cuentas con token
    When: Una causa encola una alerta y un número para cada una
    Then: Entran todas (sin pasar del tope de parámetros de asyncpg: lotes y arrays)
    """
    from src.modules.user.domain.value_objects.user_id import UserId

    ahora = AHORA
    usuarios = [UserId.generate() for _ in range(3000)]
    await db_session.execute(
        text(
            "INSERT INTO users (id, first_name, last_name, email, password, created_at,"
            " updated_at, email_verified, failed_login_attempts, is_admin)"
            " SELECT u, 'A', 'B', u || '@example.com', 'x', now(), now(), true, 0, false"
            " FROM unnest(CAST(:ids AS varchar[])) AS u"
        ),
        {"ids": [str(u.value) for u in usuarios]},
    )
    await db_session.execute(
        text(
            "INSERT INTO user_devices (id, user_id, device_name, user_agent, ip_address,"
            " fingerprint_hash, is_active, last_used_at, created_at)"
            " SELECT gen_random_uuid()::text, u, 'iPhone', 'ua', '1.2.3.4', md5(u), true,"
            " now(), now() FROM unnest(CAST(:ids AS varchar[])) AS u"
        ),
        {"ids": [str(u.value) for u in usuarios]},
    )
    await db_session.execute(
        text(
            "INSERT INTO push_tokens (device_id, platform, token, apns_environment,"
            " created_at, updated_at) SELECT d.id, 'IOS', md5(d.user_id) || md5(d.id),"
            " 'production', now(), now() FROM user_devices d"
        )
    )

    entraron = await con_reloj(SQLAlchemyPushOutboxRepository(db_session), ahora).encola(
        [AvisoPush.alerta(u, PushReason.ENROLLMENTS_CLOSED, TORNEO) for u in usuarios]
        + [AvisoPush.numero(u) for u in usuarios]
    )

    assert entraron == 6000
    assert await _filas(db_session) == 6000


async def test_q23_a_badge_back_to_waiting_replaces_the_one_that_arrived_meanwhile(db_session):
    """
    Q23. Given un número de Ana reclamado y otro que llega mientras tanto (espera)
    When: El reclamado falla y vuelve a esperar
    Then: Ocupa el sitio del nuevo (uno esperando por usuario): queda uno pendiente, con
          su intento
    """
    ana = await _cuenta(db_session, "q23@example.com", "d1" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)
    await con_reloj(repo, AHORA).encola([AvisoPush.numero(ana.id)])
    lease, (aviso,) = await repo.reclama(AHORA, AHORA + timedelta(minutes=3), 10)
    await con_reloj(repo, AHORA).encola([AvisoPush.numero(ana.id)])

    aviso.fallido(AHORA)
    assert await repo.devuelve([aviso], lease) == 1

    filas = (await db_session.execute(text("select attempts from push_outbox"))).scalars().all()
    assert filas == [1]


async def test_q24_purge_goes_in_batches(db_session, monkeypatch):
    """Q24. Given cinco terminados y lotes de dos / When se purga / Then los cinco, en tres lotes."""
    from src.modules.user.infrastructure.persistence.sqlalchemy import push_outbox_repository

    monkeypatch.setattr(push_outbox_repository, "LOTE_DE_LA_PURGA", 2)
    ana = await _cuenta(db_session, "q24@example.com", "d2" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)
    alerta = AvisoPush.alerta(ana.id, PushReason.ENROLLMENTS_CLOSED)
    await con_reloj(repo, AHORA).encola([alerta] * 5)
    await db_session.execute(
        text("update push_outbox set status = 'SENT', finished_at = :f"),
        {"f": AHORA - timedelta(days=8)},
    )

    assert await repo.purga(AHORA - timedelta(days=7)) == 5
    assert await _filas(db_session) == 0


async def test_q25_the_sender_session_caps_every_query(db_session):
    """Q25. Given una sesión con tope de 100 ms / When una consulta tarda 1 s / Then se corta."""
    from sqlalchemy.exc import DBAPIError

    from src.config.tope_de_consultas import con_tope

    async with con_tope(AsyncSession(db_session.bind), 100) as sesion:
        with pytest.raises(DBAPIError):
            await sesion.execute(text("select pg_sleep(1)"))


async def test_q26_leases_are_judged_by_the_database_clock(db_session):
    """
    Q26. Given un aviso reclamado con plazo
    When: Otra vuelta reclama con su reloj adelantado una hora (el de la base no)
    Then: No lo coge: el plazo lo mide la base de datos, igual para todos los procesos
    """
    ana = await _cuenta(db_session, "q26@example.com", "d3" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)
    await con_reloj(repo, AHORA).encola([AvisoPush.numero(ana.id)])
    await repo.reclama(AHORA, AHORA + timedelta(minutes=3), 10)

    adelantado = AHORA + timedelta(hours=1)
    _, otra_vez = await repo.reclama(adelantado, adelantado + timedelta(minutes=3), 10)

    assert otra_vez == []


async def test_q27_one_friend_request_alert_per_pair_and_day(db_session):
    """
    Q27. Given una solicitud de Luis a Ana que ya sonó
    When: Luis la repite a las 5 h, y a las 25 h
    Then: La de las 5 h solo cambia el número; la de las 25 h vuelve a sonar
    """
    ana = await _cuenta(db_session, "q27a@example.com", "d4" * 32)
    luis = await _cuenta(db_session, "q27l@example.com")
    repo = SQLAlchemyPushOutboxRepository(db_session)
    solicitud = AvisoPush.alerta(ana.id, PushReason.FRIEND_REQUEST, actor_id=luis.id)

    for horas in (0, 5, 25):
        await con_reloj(repo, AHORA + timedelta(hours=horas)).encola([solicitud])

    tipos = (
        (await db_session.execute(text("select kind from push_outbox order by created_at")))
        .scalars()
        .all()
    )
    assert tipos == ["ALERT", "BADGE", "ALERT"]


async def test_q28_a_stale_lease_cannot_touch_the_waiting_badge(db_session):
    """
    Q28. Given un número reclamado (L1), un nuevo que espera, y la fila reclamada otra vez
         por otra vuelta (L2)
    When: La vuelta vieja (L1) lo devuelve como pendiente
    Then: No cambia nada: el que espera sigue ahí y la reclamada sigue siendo de L2
    """
    ana = await _cuenta(db_session, "q28@example.com", "d5" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)
    await con_reloj(repo, AHORA).encola([AvisoPush.numero(ana.id)])
    vieja, (reclamado,) = await repo.reclama(AHORA, AHORA + timedelta(minutes=3), 10)
    await db_session.execute(
        text("update push_outbox set leased_until = leased_until - interval '1 hour'")
    )
    nueva, _ = await repo.reclama(AHORA, AHORA + timedelta(minutes=3), 10)
    await con_reloj(repo, AHORA).encola([AvisoPush.numero(ana.id)])
    reclamado.fallido(AHORA)

    assert await repo.devuelve([reclamado], vieja) == 0

    filas = (
        (
            await db_session.execute(
                text("select lease_id from push_outbox order by created_at, lease_id")
            )
        )
        .scalars()
        .all()
    )
    assert sorted(str(f) for f in filas) == sorted([str(nueva), "None"])


async def test_q29_two_returned_badges_of_one_user_leave_one_waiting(db_session):
    """
    Q29. Given dos números del mismo usuario reclamados en una vuelta, los dos fallidos
    When: Se devuelven
    Then: Uno vuelve a esperar y el otro queda descartado (el índice único se respeta)
    """
    ana = await _cuenta(db_session, "q29@example.com", "d6" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)
    await con_reloj(repo, AHORA).encola([AvisoPush.numero(ana.id)])
    await repo.reclama(AHORA, AHORA + timedelta(minutes=3), 10)
    await db_session.execute(
        text("update push_outbox set leased_until = leased_until - interval '1 hour'")
    )
    await con_reloj(repo, AHORA).encola([AvisoPush.numero(ana.id)])
    lease, avisos = await repo.reclama(AHORA, AHORA + timedelta(minutes=3), 10)
    assert len(avisos) == 2
    for aviso in avisos:
        aviso.fallido(AHORA)

    assert await repo.devuelve(avisos, lease) == 2

    estados = sorted(
        (await db_session.execute(text("select status from push_outbox"))).scalars().all()
    )
    assert estados == ["DROPPED", "PENDING"]


async def test_q30_pending_alerts_follow_their_republished_event(db_session):
    """
    Q30. Given dos alertas pendientes del evento viejo y una ya enviada
    When: El evento se sustituye por uno igual
    Then: Las pendientes pasan al nuevo; la enviada se queda como estaba
    """
    from src.modules.user.domain.value_objects.aviso_push import PushSource

    ana = await _cuenta(db_session, "q30@example.com", "d7" * 32)
    repo = SQLAlchemyPushOutboxRepository(db_session)
    alerta = AvisoPush.alerta(
        ana.id,
        PushReason.HANDICAPS_NOT_UPDATED,
        TORNEO,
        source=(PushSource.ACTIVITY_EVENT, "11111111-1111-1111-1111-111111111111"),
    )
    await con_reloj(repo, AHORA).encola([alerta, alerta, alerta])
    await db_session.execute(
        text(
            "update push_outbox set status = 'SENT' where id = (select min(id::text)::uuid from push_outbox)"
        )
    )

    await repo.traslada_origenes(
        {"11111111-1111-1111-1111-111111111111": "22222222-2222-2222-2222-222222222222"}
    )

    filas = (await db_session.execute(text("select status, source_id from push_outbox"))).all()
    assert sorted((f.status, f.source_id) for f in filas) == [
        ("PENDING", "22222222-2222-2222-2222-222222222222"),
        ("PENDING", "22222222-2222-2222-2222-222222222222"),
        ("SENT", "11111111-1111-1111-1111-111111111111"),
    ]


async def test_q31_withdrawals_are_noted_for_the_badge_and_then_cleared(db_session):
    """
    Q31. Given un aviso de Ana publicado desde una competición
    When: Se retira por competición (sin usuario)
    Then: El repositorio lo apunta como retirado (de Ana, su tipo) una vez
    """
    ana = await _cuenta(db_session, "q31@example.com")
    repo = SQLAlchemyActivityEventRepository(db_session)
    await repo.add_many(
        [
            ActivityEvent.create(
                user_id=ana.id,
                type=ActivityEventType.ENROLLMENT_CONFIRMED,
                occurred_at=AHORA,
                source_match_id="c-1",
                payload=TORNEO,
            )
        ]
    )

    await repo.delete_for_competition("c-1", [ActivityEventType.ENROLLMENT_CONFIRMED])

    (retirado,) = repo.pop_withdrawn()
    assert (retirado.user_id, retirado.type) == (ana.id, ActivityEventType.ENROLLMENT_CONFIRMED)
    assert repo.pop_withdrawn() == []


async def test_q32_withdrawals_are_forgotten_when_their_transaction_ends(db_session):
    """
    Q32. Given avisos de Ana retirados sin pedirlos
    When: Acaba un SAVEPOINT, y luego la transacción (se deshace) y otra (confirma)
    Then: El SAVEPOINT no los olvida; el fin de cada transacción, sí: nada se cuela en el
          aviso de una transacción posterior
    """
    # El id antes de confirmar: tras un rollback la entidad caduca y leerla es E/S
    ana_id = (await _cuenta(db_session, "q32@example.com")).id
    await db_session.commit()
    repo = SQLAlchemyActivityEventRepository(db_session)

    async def publica_y_retira(origen):
        await repo.add_many(
            [
                ActivityEvent.create(
                    user_id=ana_id,
                    type=ActivityEventType.ENROLLMENT_CONFIRMED,
                    occurred_at=AHORA,
                    source_match_id=origen,
                    payload={**TORNEO, "competition_id": origen},
                )
            ]
        )
        await repo.delete_for_competition(origen, [ActivityEventType.ENROLLMENT_CONFIRMED])

    async with db_session.begin_nested():
        await publica_y_retira("c-1")
    assert len(repo.pop_withdrawn()) == 1
    await publica_y_retira("c-2")
    await db_session.rollback()
    assert repo.pop_withdrawn() == []
    # En la transacción siguiente, solo lo suyo: lo de la deshecha no se cuela
    await publica_y_retira("c-3")
    assert len(repo.pop_withdrawn()) == 1
    await publica_y_retira("c-4")
    await db_session.commit()
    assert repo.pop_withdrawn() == []
    await publica_y_retira("c-5")
    assert len(repo.pop_withdrawn()) == 1


async def test_q33_a_second_enqueue_in_one_transaction_does_not_touch_its_badges_again(db_session):
    """
    Q33. Given el número de Ana encolado en una transacción (con su fila ya bloqueada)
    When: Otra llamada de la misma transacción vuelve a encolar el de Ana y el de Bea; y
          después, en otra transacción, el de Ana
    Then: En la misma transacción el de Ana no se vuelve a tocar (ni a bloquear: siempre en
          el mismo orden) y el de Bea entra; en la siguiente, el de Ana sí se toca
    """
    ana = await _cuenta(db_session, "q33a@example.com", "d1" * 32)
    bea = await _cuenta(db_session, "q33b@example.com", "d2" * 32)
    await db_session.commit()
    repo = SQLAlchemyPushOutboxRepository(db_session)

    async def due_de(user):
        filas = await db_session.execute(
            text("select due_at from push_outbox where user_id = :u"), {"u": str(user.value)}
        )
        return filas.scalar_one()

    await con_reloj(repo, AHORA).encola([AvisoPush.numero(ana.id)])
    await con_reloj(repo, AHORA + timedelta(minutes=1)).encola(
        [AvisoPush.numero(ana.id), AvisoPush.numero(bea.id)]
    )
    assert await due_de(ana.id) == AHORA
    assert await due_de(bea.id) == AHORA + timedelta(minutes=1)
    await db_session.commit()

    await con_reloj(repo, AHORA + timedelta(minutes=2)).encola([AvisoPush.numero(ana.id)])

    assert await due_de(ana.id) == AHORA + timedelta(minutes=2)


async def test_q34_what_is_withdrawn_is_seen_by_any_repository_of_the_session(db_session):
    """
    Q34. Given un aviso de Ana retirado por un repositorio
    When: Otro repositorio de Actividad sobre la misma sesión lo pide, en la misma transacción
    Then: Lo ve (una sola lista por transacción), y el primero ya no
    """
    ana = await _cuenta(db_session, "q34@example.com")
    uno = SQLAlchemyActivityEventRepository(db_session)
    await uno.add_many(
        [
            ActivityEvent.create(
                user_id=ana.id,
                type=ActivityEventType.ENROLLMENT_CONFIRMED,
                occurred_at=AHORA,
                source_match_id="c-34",
                payload={**TORNEO, "competition_id": "c-34"},
            )
        ]
    )
    await uno.delete_for_competition("c-34", [ActivityEventType.ENROLLMENT_CONFIRMED])

    otro = SQLAlchemyActivityEventRepository(db_session)

    assert [r.user_id for r in otro.pop_withdrawn()] == [ana.id]
    assert uno.pop_withdrawn() == []


async def test_replacing_alerts_rewrites_only_the_pending_ones(db_session):
    """
    Given: tres alertas «pide entrar» de un evento, una ya enviada
    When: se sustituyen por la alerta «se ha unido» del evento nuevo
    Then: las pendientes pasan a su motivo, datos, actor, grupo y origen; la enviada, igual
    """
    from src.modules.user.domain.value_objects.aviso_push import PushSource

    ana = await _cuenta(db_session, "sustituye@example.com", "e8" * 32)
    juan = await _cuenta(db_session, "juan-sustituye@example.com")
    repo = SQLAlchemyPushOutboxRepository(db_session)
    viejo, nuevo = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
    pidio = AvisoPush.alerta(
        ana.id,
        PushReason.INVITE_LINK_ENTRY_REQUESTED,
        {"competition_id": "c-1", "competition_name": "Copa"},
        actor_id=juan.id,
        source=(PushSource.ACTIVITY_EVENT, viejo),
    )
    await con_reloj(repo, AHORA).encola([pidio, pidio, pidio])
    await db_session.execute(
        text(
            "update push_outbox set status = 'SENT' where id = (select min(id::text)::uuid from push_outbox)"
        )
    )
    entro = AvisoPush.alerta(
        ana.id,
        PushReason.INVITE_LINK_JOINED,
        {"competition_id": "c-1", "competition_name": "Copa de Invierno"},
        actor_id=juan.id,
        source=(PushSource.ACTIVITY_EVENT, nuevo),
    )

    await repo.sustituye_alertas({viejo: entro})

    filas = (
        await db_session.execute(
            text("select status, reason, group_key, source_id, params from push_outbox")
        )
    ).all()
    assert sorted((f.status, f.reason, f.group_key, f.source_id) for f in filas) == [
        ("PENDING", "INVITE_LINK_JOINED", "INVITE_LINK_JOINED:c-1", nuevo),
        ("PENDING", "INVITE_LINK_JOINED", "INVITE_LINK_JOINED:c-1", nuevo),
        ("SENT", "INVITE_LINK_ENTRY_REQUESTED", "INVITE_LINK_ENTRY_REQUESTED:c-1", viejo),
    ]
    assert {f.params["competition_name"] for f in filas if f.status == "PENDING"} == {
        "Copa de Invierno"
    }
