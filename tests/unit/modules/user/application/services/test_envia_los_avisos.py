"""
El envío de la cola de avisos al móvil (ADR-063, tabla del dueño del 4 dic 2026).

    #   lo que hay en la cola de un usuario              | lo que sale
    ----|-----------------------------------------------|---------------------------------
    E1  una alerta                                     | su texto, su ruta y el número
    E2  dos alertas distintas                          | una: «Tienes 2 novedades», /feed
    E3  varios BADGE                                   | un solo número, sin texto
    E4  una alerta y BADGE                             | la alerta (lleva el número)
    E5  una alerta de 23:00 a 08:00                    | espera a las 08:00; sale el número
    E6  las de la noche, a las 08:00                   | una, «Tienes N novedades»
    E7  «se ha apuntado» con otro enviado hace < 10 min | espera a los 10 min y sale junto
    E8  un dispositivo que ya no vale y otro que sí    | enviado; el token malo, fuera
    E9  todos fallan                                   | se reintenta a los 30 s
    E10 sin tokens, o sin proveedor de su plataforma   | descartado
    E11 se acaba el plazo de la reclamación            | lo que queda, suelto sin tocar
    E12 el proveedor lanza                             | un fallo, no rompe la vuelta
    E13 la solicitud de amistad                        | con el nombre de quien la manda
    E14 purga                                          | los terminados hace > 7 días
"""

import logging
from datetime import datetime, timedelta

import pytest

from src.modules.user.application.ports.push_sender_port import (
    Entrega,
    MensajePush,
    ResultadoDelEnvio,
)
from src.modules.user.application.services.envia_los_avisos import EnviaLosAvisos
from src.modules.user.domain.entities.aviso_en_cola import OutboxStatus
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_device import UserDevice
from src.modules.user.domain.value_objects.aviso_push import AvisoPush, PushKind, PushReason
from src.modules.user.domain.value_objects.device_fingerprint import DeviceFingerprint
from src.modules.user.domain.value_objects.push_token import PushPlatform, PushToken
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.domain.value_objects.country_code import CountryCode
from tests.ayudas_de_la_cola import con_reloj, hexadecimal

pytestmark = pytest.mark.asyncio

# 12:00 en Madrid (invierno, UTC+1)
MEDIODIA = datetime(2026, 12, 4, 11, 0)
TORNEO = {"competition_id": "c-1", "competition_name": "Torneo de Navidad"}


class Reloj:
    def __init__(self, ahora: datetime):
        self.ahora = ahora

    def __call__(self) -> datetime:
        return self.ahora


# Los tokens de iOS son hexadecimales: los tests los nombran y aquí se traducen
_NOMBRES: dict[str, str] = {}


def _nombre(valor: str) -> str:
    """El nombre con el que el test conoce un token (el mismo, si es de Android)."""
    return _NOMBRES.get(valor, valor)


class SenderFalso:
    """Apunta lo que manda; cada token responde lo que se le diga (SENT por defecto)."""

    def __init__(self, plataformas=(PushPlatform.IOS, PushPlatform.ANDROID)):
        self.plataformas = set(plataformas)
        self.enviados: list[tuple[str, MensajePush]] = []
        self.respuestas: dict[str, ResultadoDelEnvio | Entrega | Exception] = {}

    def acepta(self, plataforma: PushPlatform) -> bool:
        return plataforma in self.plataformas

    async def envia(self, token: PushToken, mensaje: MensajePush) -> Entrega:
        self.enviados.append((_nombre(token.value), mensaje))
        respuesta = self.respuestas.get(_nombre(token.value), ResultadoDelEnvio.SENT)
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta if isinstance(respuesta, Entrega) else Entrega(respuesta)


class CausasFalsas:
    """Bloqueos y orígenes retirados, como los diría el módulo social."""

    def __init__(self):
        self.bloqueos: set[frozenset] = set()
        self.retirados: set[str] = set()

    async def bloqueadas(self, parejas):
        return {p for p in parejas if frozenset(p) in self.bloqueos}

    async def siguen(self, origenes):
        return {o for o in origenes if o[1] not in self.retirados}


class NumeroFalso:
    def __init__(self, numero: int = 4):
        self.numero = numero

    async def de(self, user_id) -> int:
        return self.numero


def _usuario(nombre: str = "Ana", pais: str | None = "ES") -> User:
    usuario = User.create(
        first_name=nombre,
        last_name="Pérez",
        email_str=f"{nombre.lower()}@example.com",
        plain_password="SecureP@ssw0rd123!",
    )
    usuario._country_code = CountryCode(pais) if pais else None
    return usuario


async def _con_dispositivo(uow, usuario, token: str, plataforma: str = "IOS") -> None:
    dispositivo = UserDevice.create(
        usuario.id, DeviceFingerprint.create(f"agente {token}", "203.0.113.7")
    )
    await uow.user_devices.save(dispositivo)
    await uow.push_tokens.save_for_device(
        dispositivo.id,
        PushToken.crear(plataforma, _valor(token, plataforma), None),
        datetime(2026, 12, 1),
    )


async def _escena(*tokens: str, pais: str | None = "ES"):
    uow = InMemoryUnitOfWork()
    ana = _usuario("Ana", pais)
    await uow.users.save(ana)
    for token in tokens or ("ios-token-1",):
        plataforma = "ANDROID" if token.startswith("android") else "IOS"
        await _con_dispositivo(uow, ana, token, plataforma)
    uow.push_outbox.con_tokens.add(ana.id)
    return uow, ana


def _valor(token: str, plataforma: str) -> str:
    if plataforma != "IOS":
        return token
    valor = hexadecimal(token)
    _NOMBRES[valor] = token
    return valor


def _envio(uow, sender, reloj, numero: int = 4, causas=None) -> EnviaLosAvisos:
    return EnviaLosAvisos(
        uow, sender, NumeroFalso(numero), reloj=reloj, causas=causas or CausasFalsas()
    )


async def _vuelta(envio: EnviaLosAvisos):
    lease_id, avisos = await envio.reclama()
    return await envio.procesa(lease_id, avisos)


def _estados(uow) -> list[OutboxStatus]:
    return [f.status for f in uow.push_outbox.filas.values()]


class TestEnviaLosAvisos:
    async def test_procesa_one_alert_sends_its_text_route_and_badge(self):
        """
        Given: Una invitación a un torneo en la cola (E1)
        When: Pasa la vuelta a mediodía
        Then: Sale su texto en español, la ruta de las invitaciones y el número; enviado
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [AvisoPush.alerta(ana.id, PushReason.INVITED_TO_TOURNAMENT, TORNEO)]
        )
        sender = SenderFalso()

        resumen = await _vuelta(_envio(uow, sender, Reloj(MEDIODIA), numero=7))

        assert sender.enviados == [
            (
                "ios-token-1",
                MensajePush(7, "Te han invitado a Torneo de Navidad", "/player/invitations"),
            )
        ]
        assert _estados(uow) == [OutboxStatus.SENT]
        assert resumen.alertas == 1

    async def test_procesa_alert_for_a_foreign_country_is_in_english(self):
        """
        Given: Una cuenta de Gran Bretaña con una inscripción aprobada
        When: Pasa la vuelta
        Then: El texto, en inglés
        """
        uow, ana = await _escena(pais="GB")
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
        )
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert sender.enviados[0][1].cuerpo == "Your entry to Torneo de Navidad has been approved"
        assert sender.enviados[0][1].ruta == "/competitions/c-1"

    async def test_procesa_two_alerts_sends_one_summary_to_activity(self):
        """
        Given: Dos alertas distintas a la vez (E2)
        When: Pasa la vuelta
        Then: Una sola, «Tienes 2 novedades», a Actividad; las dos enviadas
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [
                AvisoPush.alerta(ana.id, PushReason.INVITED_TO_TOURNAMENT, TORNEO),
                AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO),
            ]
        )
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert [m for _, m in sender.enviados] == [MensajePush(4, "Tienes 2 novedades", "/feed")]
        assert _estados(uow) == [OutboxStatus.SENT, OutboxStatus.SENT]

    async def test_procesa_badges_only_sends_one_silent_number(self):
        """
        Given: Un número reclamado por una vuelta que se cayó (su plazo pasó) y otro que
               llegó mientras tanto (E3): dos filas pendientes del mismo usuario
        When: Pasa la vuelta
        Then: Las reclama las dos y sale un solo mensaje, sin texto, con el número de
              ahora; las dos, enviadas
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        await uow.push_outbox.reclama(MEDIODIA, MEDIODIA + timedelta(seconds=1), 10)
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        assert len(uow.push_outbox.filas) == 2
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA + timedelta(seconds=5)), numero=2))

        assert [m for _, m in sender.enviados] == [MensajePush(2)]
        assert _estados(uow) == [OutboxStatus.SENT, OutboxStatus.SENT]

    async def test_procesa_alert_with_badges_sends_only_the_alert(self):
        """
        Given: Una alerta y un número (E4)
        When: Pasa la vuelta
        Then: Solo la alerta, que lleva el número; los dos enviados
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [
                AvisoPush.numero(ana.id),
                AvisoPush.alerta(ana.id, PushReason.ENROLLMENTS_CLOSED, TORNEO),
            ]
        )
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert len(sender.enviados) == 1
        assert sender.enviados[0][1].es_alerta
        assert _estados(uow) == [OutboxStatus.SENT, OutboxStatus.SENT]

    async def test_procesa_alert_at_night_waits_until_eight_and_sends_the_number(self):
        """
        Given: Una alerta a las 23:30 de Madrid (E5)
        When: Pasa la vuelta
        Then: Espera a las 08:00 (07:00 UTC), sin sumar intento, y sale solo el número
        """
        noche = datetime(2026, 12, 4, 22, 30)
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, noche).encola(
            [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
        )
        sender = SenderFalso()

        resumen = await _vuelta(_envio(uow, sender, Reloj(noche)))

        (fila,) = uow.push_outbox.filas.values()
        assert fila.status is OutboxStatus.PENDING
        assert fila.due_at == datetime(2026, 12, 5, 7, 0)
        assert fila.attempts == 0
        assert [m for _, m in sender.enviados] == [MensajePush(4)]
        assert resumen.aplazados == 1

    async def test_procesa_night_alerts_at_eight_go_out_as_one(self):
        """
        Given: Dos alertas de la noche (E6)
        When: Pasa la vuelta de las 23:30 y luego la de las 08:00
        Then: A las 08:00 sale una sola, «Tienes 2 novedades»
        """
        noche = datetime(2026, 12, 4, 22, 30)
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, noche).encola(
            [
                AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO),
                AvisoPush.alerta(ana.id, PushReason.TEE_TIME_ASSIGNED, TORNEO),
            ]
        )
        sender = SenderFalso()
        reloj = Reloj(noche)
        envio = _envio(uow, sender, reloj)
        await _vuelta(envio)

        reloj.ahora = datetime(2026, 12, 5, 7, 0)
        await _vuelta(envio)

        assert sender.enviados[-1][1] == MensajePush(4, "Tienes 2 novedades", "/feed")
        assert _estados(uow) == [OutboxStatus.SENT, OutboxStatus.SENT]

    async def test_procesa_player_joined_within_ten_minutes_waits_and_groups(self):
        """
        Given: Un «se ha apuntado» enviado y, dos minutos después, otros dos de la misma
               competición (E7)
        When: Pasan las vueltas a los 2 y a los 10 minutos
        Then: A los 2 esperan (y el número, igual que el que ya llevó la alerta, no se
              repite); a los 10, uno: «2 jugadores se han apuntado a Torneo de Navidad»
        """
        uow, ana = await _escena()
        sender = SenderFalso()
        reloj = Reloj(MEDIODIA)
        envio = _envio(uow, sender, reloj)
        joined = AvisoPush.alerta(ana.id, PushReason.PLAYER_JOINED, TORNEO)
        await con_reloj(uow.push_outbox, MEDIODIA).encola([joined])
        await _vuelta(envio)
        assert sender.enviados[-1][1].cuerpo == "Alguien se ha apuntado a Torneo de Navidad"

        reloj.ahora = MEDIODIA + timedelta(minutes=2)
        await con_reloj(uow.push_outbox, reloj.ahora).encola([joined, joined])
        await _vuelta(envio)
        assert len(sender.enviados) == 1

        reloj.ahora = MEDIODIA + timedelta(minutes=10)
        await _vuelta(envio)
        assert sender.enviados[-1][1] == MensajePush(
            4, "2 jugadores se han apuntado a Torneo de Navidad", "/competitions/c-1"
        )
        assert set(_estados(uow)) == {OutboxStatus.SENT}

    async def test_procesa_invalid_device_removes_its_token_and_keeps_the_other(self):
        """
        Given: Dos dispositivos, uno que ya no vale (E8)
        When: Pasa la vuelta
        Then: Enviado (llegó al otro) y el token malo fuera
        """
        uow, ana = await _escena("ios-malo", "android-bueno")
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        sender = SenderFalso()
        sender.respuestas["ios-malo"] = ResultadoDelEnvio.INVALID_DEVICE

        resumen = await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert _estados(uow) == [OutboxStatus.SENT]
        assert [t.value for t in await uow.push_tokens.find_for_user(ana.id)] == ["android-bueno"]
        assert resumen.dispositivos_quitados == 1

    async def test_procesa_all_failing_retries_after_thirty_seconds(self):
        """
        Given: Un dispositivo cuyo proveedor falla (E9)
        When: Pasa la vuelta
        Then: Pendiente, un intento y vuelve a tocar a los 30 s
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
        )
        sender = SenderFalso()
        sender.respuestas["ios-token-1"] = ResultadoDelEnvio.FAILED

        resumen = await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        (fila,) = uow.push_outbox.filas.values()
        assert fila.status is OutboxStatus.PENDING
        assert fila.attempts == 1
        assert fila.due_at == MEDIODIA + timedelta(seconds=30)
        assert fila.lease_id is None
        assert resumen.fallidos == 1

    async def test_procesa_only_invalid_devices_drops_the_rows(self):
        """
        Given: Un único dispositivo, que ya no vale
        When: Pasa la vuelta
        Then: Descartado (no queda a quién mandarlo) y el token fuera
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        sender = SenderFalso()
        sender.respuestas["ios-token-1"] = ResultadoDelEnvio.INVALID_DEVICE

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert _estados(uow) == [OutboxStatus.DROPPED]
        assert await uow.push_tokens.find_for_user(ana.id) == []

    @pytest.mark.parametrize("plataformas", [(), (PushPlatform.ANDROID,)])
    async def test_procesa_without_usable_tokens_drops_without_sending(self, plataformas):
        """
        Given: Un iPhone y, o ningún proveedor, o solo el de Android (E10)
        When: Pasa la vuelta
        Then: Descartado, sin mandar nada
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        sender = SenderFalso(plataformas)

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert sender.enviados == []
        assert _estados(uow) == [OutboxStatus.DROPPED]

    async def test_procesa_past_the_lease_margin_releases_the_rest_untouched(self):
        """
        Given: Avisos reclamados de dos usuarios y un reloj que ya pasó el margen (E11)
        When: Se procesan
        Then: No se manda nada; quedan pendientes, sin intento y sueltos
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        reloj = Reloj(MEDIODIA)
        sender = SenderFalso()
        envio = _envio(uow, sender, reloj)
        lease_id, avisos = await envio.reclama()

        class RelojQueCorre:
            def __init__(self):
                self.llamadas = 0

            def __call__(self):
                self.llamadas += 1
                return MEDIODIA if self.llamadas == 1 else MEDIODIA + timedelta(minutes=5)

        envio._reloj = RelojQueCorre()
        resumen = await envio.procesa(lease_id, avisos)

        assert sender.enviados == []
        (fila,) = uow.push_outbox.filas.values()
        assert (fila.status, fila.attempts, fila.lease_id) == (OutboxStatus.PENDING, 0, None)
        assert resumen.soltados == 1

    async def test_procesa_provider_raising_counts_as_a_failure(self):
        """
        Given: Un proveedor que lanza una excepción (E12)
        When: Pasa la vuelta
        Then: Un fallo, sin romper la vuelta
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        sender = SenderFalso()
        sender.respuestas["ios-token-1"] = RuntimeError("caído")

        resumen = await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert resumen.fallidos == 1
        assert next(iter(uow.push_outbox.filas.values())).attempts == 1

    async def test_procesa_friend_request_uses_the_sender_display_name(self):
        """
        Given: Una solicitud de amistad de Luis (E13)
        When: Pasa la vuelta
        Then: «Luis Pérez quiere ser tu amigo», a Amigos
        """
        uow, ana = await _escena()
        luis = _usuario("Luis")
        await uow.users.save(luis)
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [AvisoPush.alerta(ana.id, PushReason.FRIEND_REQUEST, actor_id=luis.id)]
        )
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert sender.enviados[0][1] == MensajePush(4, "Luis Pérez quiere ser tu amigo", "/friends")

    async def test_purga_removes_finished_rows_older_than_seven_days(self):
        """
        Given: Un aviso enviado hace 8 días y otro hace 6 (E14)
        When: Se purga
        Then: Solo el de hace 8 días se va
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [AvisoPush.numero(ana.id), AvisoPush.alerta(ana.id, PushReason.ENROLLMENTS_CLOSED)]
        )
        viejo, nuevo = uow.push_outbox.filas.values()
        viejo.enviado(MEDIODIA - timedelta(days=8))
        nuevo.enviado(MEDIODIA - timedelta(days=6))

        borrados = await _envio(uow, SenderFalso(), Reloj(MEDIODIA)).purga()

        assert borrados == 1
        assert list(uow.push_outbox.filas.values()) == [nuevo]


class NumeroQueFallaPara:
    """El número de todos menos de uno, cuyo cálculo revienta."""

    def __init__(self, quien):
        self.quien = quien

    async def de(self, user_id) -> int:
        if user_id == self.quien:
            raise RuntimeError("se cayó la consulta")
        return 4


class TestRevisionDelEnvio:
    async def test_procesa_one_user_failing_does_not_stop_the_others(self):
        """
        Given: Dos usuarios en la cola; el número del primero revienta
        When: Pasa la vuelta
        Then: El segundo recibe lo suyo; los avisos del primero suman un fallo (vuelven a
              los 30 s) y quedan sueltos: la cola no se congela
        """
        uow, ana = await _escena("ios-ana")
        luis = _usuario("Luis")
        await uow.users.save(luis)
        await _con_dispositivo(uow, luis, "ios-luis")
        uow.push_outbox.con_tokens.add(luis.id)
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [AvisoPush.numero(ana.id), AvisoPush.numero(luis.id)]
        )
        sender = SenderFalso()
        envio = EnviaLosAvisos(uow, sender, NumeroQueFallaPara(ana.id), reloj=Reloj(MEDIODIA))

        resumen = await _vuelta(envio)

        filas = {f.user_id: f for f in uow.push_outbox.filas.values()}
        assert [t for t, _ in sender.enviados] == ["ios-luis"]
        assert filas[luis.id].status is OutboxStatus.SENT
        assert (filas[ana.id].attempts, filas[ana.id].lease_id) == (1, None)
        assert filas[ana.id].due_at == MEDIODIA + timedelta(seconds=30)
        assert resumen.usuarios_fallidos == 1

    async def test_procesa_lease_ending_between_devices_stops_before_the_next_send(self):
        """
        Given: Un usuario con dos dispositivos y el plazo que se acaba tras el primer envío
        When: Pasa la vuelta
        Then: Solo sale al primero; como llegó, enviado (el segundo no lo recibe dos veces)
        """
        uow, ana = await _escena("ios-uno", "ios-dos")
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        sender = SenderFalso()
        reloj = Reloj(MEDIODIA)
        envio = _envio(uow, sender, reloj)
        lease_id, avisos = await envio.reclama()

        async def envia_y_pasa_el_tiempo(token, mensaje):
            sender.enviados.append((_nombre(token.value), mensaje))
            reloj.ahora = MEDIODIA + timedelta(minutes=5)
            return Entrega(ResultadoDelEnvio.SENT)

        sender.envia = envia_y_pasa_el_tiempo
        await envio.procesa(lease_id, avisos)

        assert len(sender.enviados) == 1
        assert _estados(uow) == [OutboxStatus.SENT]

    async def test_procesa_lease_over_before_any_send_releases_untouched(self):
        """
        Given: Una alerta de noche que se aplazaría, y el plazo acabado antes de mandar
        When: Se procesa
        Then: Nada sale y el aviso queda como estaba: sin aplazar, sin intento y suelto
        """
        noche = datetime(2026, 12, 4, 22, 30)
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, noche).encola(
            [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
        )
        sender = SenderFalso()
        llamadas = {"n": 0}

        def reloj():
            llamadas["n"] += 1
            # Reclamar, el límite y empezar el usuario, a tiempo; el envío, tarde
            return noche if llamadas["n"] <= 4 else noche + timedelta(minutes=5)

        envio = EnviaLosAvisos(uow, sender, NumeroFalso(), reloj=reloj)
        lease_id, avisos = await envio.reclama()
        resumen = await envio.procesa(lease_id, avisos)

        (fila,) = uow.push_outbox.filas.values()
        assert sender.enviados == []
        assert (fila.due_at, fila.attempts, fila.lease_id) == (noche, 0, None)
        assert resumen.soltados == 1

    async def test_procesa_summary_counts_a_group_once(self):
        """
        Given: Dos «se ha apuntado» de una competición y una inscripción aprobada
        When: Pasa la vuelta
        Then: «Tienes 2 novedades»: el grupo cuenta una
        """
        uow, ana = await _escena()
        joined = AvisoPush.alerta(ana.id, PushReason.PLAYER_JOINED, TORNEO)
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [joined, joined, AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
        )
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert sender.enviados[0][1].cuerpo == "Tienes 2 novedades"

    async def test_procesa_group_held_into_the_night_waits_until_eight(self):
        """
        Given: Un «se ha apuntado» enviado a las 22:55 de Madrid y otro a las 23:01
        When: Pasan las vueltas de las 23:01 y de las 23:05
        Then: A las 23:01 espera al grupo (23:05); a las 23:05 ya es de noche: a las 08:00
        """
        a_las_2255 = datetime(2026, 12, 4, 21, 55)
        uow, ana = await _escena()
        joined = AvisoPush.alerta(ana.id, PushReason.PLAYER_JOINED, TORNEO)
        reloj = Reloj(a_las_2255)
        envio = _envio(uow, SenderFalso(), reloj)
        await con_reloj(uow.push_outbox, a_las_2255).encola([joined])
        await _vuelta(envio)

        reloj.ahora = a_las_2255 + timedelta(minutes=6)
        await con_reloj(uow.push_outbox, reloj.ahora).encola([joined])
        await _vuelta(envio)
        pendiente = next(
            f for f in uow.push_outbox.filas.values() if f.status is OutboxStatus.PENDING
        )
        assert pendiente.due_at == a_las_2255 + timedelta(minutes=10)

        reloj.ahora = a_las_2255 + timedelta(minutes=10)
        await _vuelta(envio)
        assert pendiente.id in uow.push_outbox.filas
        assert uow.push_outbox.filas[pendiente.id].due_at == datetime(2026, 12, 5, 7, 0)


class TestCaducidadYNumeroSinCambio:
    async def test_procesa_alert_older_than_twelve_hours_is_dropped(self):
        """
        Given: Una alerta encolada hace 13 h (reintentos, una caída)
        When: Pasa la vuelta
        Then: Se descarta sin sonar; el número sí sale
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA - timedelta(hours=13)).encola(
            [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
        )
        sender = SenderFalso()

        resumen = await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert _estados(uow) == [OutboxStatus.DROPPED]
        assert [m for _, m in sender.enviados] == [MensajePush(4)]
        assert resumen.caducados == 1

    async def test_procesa_night_held_alert_older_than_twelve_hours_still_goes(self):
        """
        Given: Una alerta de las 19:30 que no salió hasta la noche y esperó a las 08:00
        When: Pasan la vuelta de las 23:30 y la de las 08:00 (12 h 30 después)
        Then: A las 08:00 sale: la aplazó el silencio, no caduca
        """
        a_las_1930 = datetime(2026, 12, 4, 18, 30)
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, a_las_1930).encola(
            [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
        )
        sender = SenderFalso()
        reloj = Reloj(datetime(2026, 12, 4, 22, 30))
        envio = _envio(uow, sender, reloj)
        await _vuelta(envio)

        reloj.ahora = datetime(2026, 12, 5, 7, 0)
        await _vuelta(envio)

        assert _estados(uow) == [OutboxStatus.SENT]
        assert sender.enviados[-1][1].cuerpo == "Tu inscripción en Torneo de Navidad está aprobada"

    async def test_procesa_unchanged_badge_is_not_sent_again_but_a_new_number_is(self):
        """
        Given: Un número 4 ya enviado al dispositivo
        When: Llega otro BADGE con el número aún en 4, y luego otro con el número en 5
        Then: El segundo no sale (enviado sin ruido); el tercero sí
        """
        uow, ana = await _escena()
        sender = SenderFalso()
        numero = NumeroFalso(4)
        envio = EnviaLosAvisos(uow, sender, numero, reloj=Reloj(MEDIODIA))
        for valor in (4, 4, 5):
            numero.numero = valor
            await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
            await _vuelta(envio)

        assert [m.numero for _, m in sender.enviados] == [4, 5]
        assert set(_estados(uow)) == {OutboxStatus.SENT}

    async def test_procesa_new_device_gets_the_number_even_if_unchanged(self):
        """
        Given: El número 4 ya en el iPhone de Ana, y Ana estrena un Android
        When: Llega un BADGE con el número en 4
        Then: Sale solo al Android (el iPhone ya lo tiene)
        """
        uow, ana = await _escena("ios-viejo")
        sender = SenderFalso()
        envio = _envio(uow, sender, Reloj(MEDIODIA))
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        await _vuelta(envio)
        await _con_dispositivo(uow, ana, "android-nuevo", "ANDROID")

        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        await _vuelta(envio)

        assert [t for t, _ in sender.enviados] == ["ios-viejo", "android-nuevo"]

    async def test_procesa_alert_always_carries_the_number_even_if_unchanged(self):
        """
        Given: El número 4 ya en el dispositivo
        When: Llega una alerta con el número aún en 4
        Then: Sale, con su número
        """
        uow, ana = await _escena()
        sender = SenderFalso()
        envio = _envio(uow, sender, Reloj(MEDIODIA))
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        await _vuelta(envio)

        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [AvisoPush.alerta(ana.id, PushReason.ENROLLMENTS_CLOSED, TORNEO)]
        )
        await _vuelta(envio)

        assert len(sender.enviados) == 2
        assert sender.enviados[-1][1].es_alerta and sender.enviados[-1][1].numero == 4


class TestElTokenQueVuelve:
    @pytest.mark.parametrize(
        ("desde", "se_quita"),
        [(datetime(2026, 11, 30), False), (datetime(2026, 12, 2), True), (None, True)],
    )
    async def test_procesa_gone_device_is_removed_only_if_saved_before(self, desde, se_quita):
        """
        Given: Un token guardado el 1 dic y APNs que dice que no vale desde `desde`
        When: Pasa la vuelta
        Then: Se quita solo si se guardó antes de esa fecha (o si no la dice): uno
              guardado después es un registro nuevo
        """
        from src.modules.user.application.ports.push_sender_port import Entrega

        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        sender = SenderFalso()
        sender.respuestas["ios-token-1"] = Entrega(ResultadoDelEnvio.INVALID_DEVICE, desde)

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        quedan = await uow.push_tokens.find_for_user(ana.id)
        assert (quedan == []) is se_quita

    async def test_procesa_token_saved_again_gets_the_number_again(self):
        """
        Given: El número 4 ya en el dispositivo de Ana
        When: La app vuelve a guardar el token (reinstalada) y llega un BADGE aún en 4
        Then: Sale otra vez: un token guardado recibe el número
        """
        uow, ana = await _escena()
        sender = SenderFalso()
        envio = _envio(uow, sender, Reloj(MEDIODIA))
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        await _vuelta(envio)
        (dispositivo,) = list(uow.push_tokens._tokens)
        await uow.push_tokens.save_for_device(
            dispositivo, PushToken.crear("IOS", _valor("ios-token-1", "IOS"), None), MEDIODIA
        )

        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        await _vuelta(envio)

        assert [m.numero for _, m in sender.enviados] == [4, 4]


class TestSegundaRevision:
    async def test_friend_request_held_overnight_and_blocked_before_eight_never_sounds(self):
        """
        Given: Una solicitud de Luis a las 23:30, que espera a las 08:00
        When: A las 07:00 Ana bloquea a Luis, y pasa la vuelta de las 08:00
        Then: No suena: se descarta (sale solo el número, si cambió)
        """
        from src.modules.user.domain.value_objects.aviso_push import PushSource

        noche = datetime(2026, 12, 4, 22, 30)
        uow, ana = await _escena()
        luis = _usuario("Luis")
        await uow.users.save(luis)
        await con_reloj(uow.push_outbox, noche).encola(
            [
                AvisoPush.alerta(
                    ana.id,
                    PushReason.FRIEND_REQUEST,
                    actor_id=luis.id,
                    source=(PushSource.FRIEND_REQUEST, "solicitud-1"),
                )
            ]
        )
        sender = SenderFalso()
        reloj = Reloj(noche)
        causas = CausasFalsas()
        envio = _envio(uow, sender, reloj, causas=causas)
        await _vuelta(envio)

        causas.bloqueos.add(frozenset((ana.id, luis.id)))
        reloj.ahora = datetime(2026, 12, 5, 7, 0)
        await _vuelta(envio)

        assert not any(m.es_alerta for _, m in sender.enviados)
        assert _estados(uow) == [OutboxStatus.DROPPED]

    async def test_alert_whose_source_was_withdrawn_does_not_sound(self):
        """
        Given: Una invitación encolada cuyo evento se retiró antes de salir
        When: Pasa la vuelta
        Then: No suena; se descarta
        """
        from src.modules.user.domain.value_objects.aviso_push import PushSource

        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [
                AvisoPush.alerta(
                    ana.id,
                    PushReason.INVITED_TO_TOURNAMENT,
                    TORNEO,
                    source=(PushSource.ACTIVITY_EVENT, "evento-1"),
                )
            ]
        )
        causas = CausasFalsas()
        causas.retirados.add("evento-1")
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA), causas=causas))

        assert not any(m.es_alerta for _, m in sender.enviados)
        assert _estados(uow) == [OutboxStatus.DROPPED]

    async def test_delivered_then_saving_fails_once_is_saved_as_sent_without_resending(self):
        """
        Given: Una alerta que llega al teléfono y un guardado que falla la primera vez
        When: Pasa la vuelta
        Then: Se reintenta el guardado: enviada, sin intento y sin mandarla otra vez
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
        )
        sender = SenderFalso()
        original = uow.push_outbox.devuelve
        fallos = {"n": 0}

        async def devuelve_que_falla_una_vez(avisos, lease_id):
            if fallos["n"] == 0:
                fallos["n"] += 1
                raise RuntimeError("se cayó la base")
            return await original(avisos, lease_id)

        uow.push_outbox.devuelve = devuelve_que_falla_una_vez

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        (fila,) = uow.push_outbox.filas.values()
        assert len(sender.enviados) == 1
        assert (fila.status, fila.attempts) == (OutboxStatus.SENT, 0)

    async def test_delivered_and_saving_always_fails_is_never_a_failure(self, caplog):
        """
        Given: Una alerta que llega y un guardado que siempre falla
        When: Pasa la vuelta
        Then: No se apunta un fallo (lo reenviaría a los 30 s): sigue reclamada
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
        )

        async def devuelve_roto(avisos, lease_id):
            raise RuntimeError("se cayó la base")

        uow.push_outbox.devuelve = devuelve_roto
        with caplog.at_level(logging.WARNING):
            resumen = await _vuelta(_envio(uow, SenderFalso(), Reloj(MEDIODIA)))

        (fila,) = uow.push_outbox.filas.values()
        assert (fila.attempts, fila.lease_id is not None) == (0, True)
        assert resumen.usuarios_fallidos == 1
        # Como entregado sin guardar, no como un fallo que se apuntaría para reenviar
        assert "delivered but its state could not be saved" in caplog.text
        assert "Push pass failed for one user" not in caplog.text

    async def test_procesa_uses_the_real_lease_end_not_its_own_start(self):
        """
        Given: Avisos reclamados a las 12:00 (plazo hasta las 12:03) y una vuelta que empieza
               a las 12:02:30, con menos de un minuto de plazo
        When: Se procesan
        Then: No se manda nada: se sueltan sin tocar
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        reloj = Reloj(MEDIODIA)
        sender = SenderFalso()
        envio = _envio(uow, sender, reloj)
        lease_id, avisos = await envio.reclama()

        reloj.ahora = MEDIODIA + timedelta(minutes=2, seconds=30)
        resumen = await envio.procesa(lease_id, avisos)

        assert sender.enviados == []
        assert resumen.soltados == 1

    async def test_released_on_timeout_still_removes_the_gone_device(self):
        """
        Given: Dos dispositivos: el primero ya no vale y tras él se acaba el plazo
        When: Se procesa
        Then: Se sueltan sin enviar, pero el token del que ya no vale se quita
        """
        uow, ana = await _escena("ios-malo", "ios-bueno")
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        reloj = Reloj(MEDIODIA)
        sender = SenderFalso()
        envio = _envio(uow, sender, reloj)
        lease_id, avisos = await envio.reclama()

        async def malo_y_tarde(token, mensaje):
            sender.enviados.append((_nombre(token.value), mensaje))
            reloj.ahora = MEDIODIA + timedelta(minutes=5)
            return Entrega(ResultadoDelEnvio.INVALID_DEVICE)

        sender.envia = malo_y_tarde
        await envio.procesa(lease_id, avisos)

        assert [_nombre(t.value) for t in await uow.push_tokens.find_for_user(ana.id)] == [
            "ios-bueno"
        ]
        (fila,) = uow.push_outbox.filas.values()
        assert (fila.status, fila.attempts) == (OutboxStatus.PENDING, 0)

    async def test_reclama_takes_whole_users_alerts_first(self):
        """
        Given: Tres alertas de Ana; un número de Luis, más antiguo
        When: Se reclama con sitio para un usuario
        Then: Las tres de Ana, juntas (primero quien tiene alertas; un resumen, no tres
              alertas en dos vueltas)
        """
        uow, ana = await _escena()
        luis = _usuario("Luis")
        await uow.users.save(luis)
        uow.push_outbox.con_tokens.add(luis.id)
        await con_reloj(uow.push_outbox, MEDIODIA - timedelta(minutes=5)).encola(
            [AvisoPush.numero(luis.id)]
        )
        alerta = AvisoPush.alerta(ana.id, PushReason.ENROLLMENTS_CLOSED, TORNEO)
        await con_reloj(uow.push_outbox, MEDIODIA - timedelta(minutes=1)).encola(
            [alerta, alerta, alerta]
        )

        _, avisos = await uow.push_outbox.reclama(MEDIODIA, MEDIODIA + timedelta(minutes=3), 1)

        assert [a.user_id for a in avisos] == [ana.id] * 3

    async def test_encola_merges_a_badge_into_the_waiting_one_but_not_a_claimed_one(self):
        """
        Given: Un número de Ana en la cola, sin reclamar
        When: Se encola otro; luego se reclama y se encola un tercero
        Then: El segundo se junta en el primero (uno esperando por usuario); el tercero
              entra (el reclamado ya está saliendo y no puede llevar la causa nueva)
        """
        uow, ana = await _escena()

        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        assert len(uow.push_outbox.filas) == 1
        await uow.push_outbox.reclama(MEDIODIA, MEDIODIA + timedelta(minutes=3), 10)
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])

        assert len(uow.push_outbox.filas) == 2


class TestTerceraRevision:
    async def test_second_friend_request_within_a_day_only_badges(self):
        """
        Given: Una solicitud de Luis a Ana que ya sonó
        When: Luis vuelve a mandarla a las 5 h, y otra vez a las 25 h
        Then: La de las 5 h solo cambia el número (anti acoso); la de las 25 h suena
        """
        uow, ana = await _escena()
        luis = _usuario("Luis")
        solicitud = AvisoPush.alerta(ana.id, PushReason.FRIEND_REQUEST, actor_id=luis.id)
        cola = uow.push_outbox
        for horas in (0, 5, 25):
            await con_reloj(cola, MEDIODIA + timedelta(hours=horas)).encola([solicitud])

        tipos = sorted((f.created_at, f.kind) for f in cola.filas.values())
        assert [k for _, k in tipos] == [PushKind.ALERT, PushKind.BADGE, PushKind.ALERT]

    async def test_alert_message_expires_twelve_hours_after_queued(self):
        """
        Given: Una alerta encolada a mediodía
        When: Sale a las 12:05
        Then: El mensaje caduca a medianoche (12 h)
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
        )
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA + timedelta(minutes=5))))

        assert sender.enviados[0][1].caduca == MEDIODIA + timedelta(hours=12)

    async def test_night_held_old_alert_still_gets_some_time_to_arrive(self):
        """
        Given: Una alerta de hace 13 h que aplazó el silencio
        When: Sale a las 08:00
        Then: Caduca 10 minutos después, no en el pasado
        """
        uow, ana = await _escena()
        a_las_ocho = datetime(2026, 12, 5, 7, 0)
        await con_reloj(uow.push_outbox, a_las_ocho - timedelta(hours=13)).encola(
            [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
        )
        (fila,) = uow.push_outbox.filas.values()
        fila.quiet_held = True
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(a_las_ocho)))

        assert sender.enviados[0][1].caduca == a_las_ocho + timedelta(minutes=10)


class TestRevisionDeCodeRabbit:
    async def test_ordinary_alert_keeps_its_own_expiry(self):
        """
        Given: Una alerta encolada hace 11 h 55 min (sin silencio de por medio)
        When: Sale
        Then: Caduca a las 12 h de encolarse (dentro de 5 min), no 10 min desde ahora
        """
        uow, ana = await _escena()
        encolada = MEDIODIA - timedelta(hours=11, minutes=55)
        await con_reloj(uow.push_outbox, encolada).encola(
            [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
        )
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert sender.enviados[0][1].caduca == encolada + timedelta(hours=12)

    async def test_quiet_hours_starting_before_the_send_defer_the_alert(self):
        """
        Given: Una alerta planeada a las 22:59:59 de Madrid, que se envía a las 23:00
        When: Pasa la vuelta
        Then: La alerta espera a las 08:00 y sale solo el número
        """
        uow, ana = await _escena()
        antes = datetime(2026, 12, 4, 21, 59, 59)
        await con_reloj(uow.push_outbox, antes).encola(
            [AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO)]
        )
        sender = SenderFalso()
        reloj = Reloj(antes)
        envio = _envio(uow, sender, reloj)
        lease_id, avisos = await envio.reclama()

        async def de_noche(user_id):
            reloj.ahora = datetime(2026, 12, 4, 22, 0, 1)
            return 4

        envio._numero = type("Numero", (), {"de": staticmethod(de_noche)})()
        await envio.procesa(lease_id, avisos)

        (fila,) = uow.push_outbox.filas.values()
        assert [m.es_alerta for _, m in sender.enviados] == [False]
        assert (fila.status, fila.due_at, fila.quiet_held) == (
            OutboxStatus.PENDING,
            datetime(2026, 12, 5, 7, 0),
            True,
        )

    async def test_two_returned_badges_of_one_user_leave_one_waiting(self):
        """
        Given: Dos números del mismo usuario en una vuelta, los dos fallidos
        When: Se devuelven
        Then: Solo uno vuelve a esperar (uno por usuario); el otro, descartado
        """
        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        await uow.push_outbox.reclama(MEDIODIA, MEDIODIA + timedelta(seconds=1), 10)
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        lease_id, avisos = await uow.push_outbox.reclama(
            MEDIODIA + timedelta(seconds=5), MEDIODIA + timedelta(minutes=3), 10
        )
        for aviso in avisos:
            aviso.fallido(MEDIODIA)

        await uow.push_outbox.devuelve(avisos, lease_id)

        assert sorted(_estados(uow)) == [OutboxStatus.DROPPED, OutboxStatus.PENDING]

    async def test_a_stale_lease_cannot_touch_the_waiting_badge(self):
        """
        Given: Un número reclamado por una vuelta (L1) y otro que llegó después (espera)
        When: Otra vuelta, con una marca que no es la suya, lo devuelve como pendiente
        Then: No cambia nada: el que espera sigue ahí
        """
        from uuid import uuid4

        uow, ana = await _escena()
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        _, (reclamado,) = await uow.push_outbox.reclama(
            MEDIODIA, MEDIODIA + timedelta(minutes=3), 10
        )
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        reclamado.fallido(MEDIODIA)

        assert await uow.push_outbox.devuelve([reclamado], uuid4()) == 0
        assert len(uow.push_outbox.filas) == 2

    async def test_inactive_devices_get_nothing(self):
        """Given el único dispositivo de Ana revocado / When pasa la vuelta / Then nada sale."""
        uow, ana = await _escena()
        for dispositivo in list(uow.user_devices._devices.values()):
            dispositivo._is_active = False
        await con_reloj(uow.push_outbox, MEDIODIA).encola([AvisoPush.numero(ana.id)])
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert sender.enviados == []
