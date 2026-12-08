"""
Los avisos al móvil con las preferencias de la cuenta (ADR-064).

    #   la cuenta                                  | lo que sale
    ----|-----------------------------------------|---------------------------------------
    A1  en inglés, de España                     | el texto en inglés (manda el idioma)
    A2  en español, de Gran Bretaña              | el texto en español
    A3  sin idioma, de Gran Bretaña              | en inglés (la regla del país, como antes)
    A4  en inglés, varias alertas                | «You have 2 new updates»
    S1  zona de México, 23:30 en Madrid          | sale: allí son las 16:30
    S2  zona de Tokio, 16:00 en Madrid           | espera a las 08:00 de Tokio (23:00 UTC)
    S3  sin zona, 23:30 en Madrid                | espera a las 08:00 de Madrid (como antes)
    S4  Tokio: el silencio empieza al enviar     | espera a las 08:00 de Tokio
    S5  la hora de salida de un partido          | la del campo, tal cual (no cambia)
    S6  aplazada en Tokio y luego cambia a Madrid | a las 08:00 de Tokio se mira en Madrid:
                                                  |   es de noche, espera a sus 08:00
"""

from datetime import datetime

import pytest

from src.modules.user.application.ports.push_sender_port import MensajePush
from src.modules.user.domain.entities.aviso_en_cola import OutboxStatus
from src.modules.user.domain.value_objects.aviso_push import AvisoPush, PushReason
from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.time_zone import TimeZone
from tests.ayudas_de_la_cola import con_reloj
from tests.unit.modules.user.application.services.test_envia_los_avisos import (
    MEDIODIA,
    TORNEO,
    Reloj,
    SenderFalso,
    _envio,
    _escena,
    _vuelta,
)

pytestmark = pytest.mark.asyncio

# 23:30 en Madrid (invierno, UTC+1); 16:30 en Ciudad de México (UTC-6)
NOCHE_EN_MADRID = datetime(2026, 12, 4, 22, 30)
# 16:00 en Madrid; 00:00 del 5 en Tokio (UTC+9)
MEDIANOCHE_EN_TOKIO = datetime(2026, 12, 4, 15, 0)


async def _con(pais: str | None, language: Language | None = None, zona: str | None = None):
    uow, ana = await _escena(pais=pais)
    if language is not None:
        ana.update_preferences(language=language)
    if zona is not None:
        ana.update_preferences(time_zone=TimeZone(zona))
    return uow, ana


async def _una_alerta(uow, ana, cuando: datetime, motivo=PushReason.ENROLLMENT_APPROVED):
    await con_reloj(uow.push_outbox, cuando).encola([AvisoPush.alerta(ana.id, motivo, TORNEO)])


class TestIdioma:
    @pytest.mark.parametrize(
        ("pais", "language", "cuerpo"),
        [
            ("ES", Language.EN, "Your entry to Torneo de Navidad has been approved"),
            ("GB", Language.ES, "Tu inscripción en Torneo de Navidad está aprobada"),
            ("GB", None, "Your entry to Torneo de Navidad has been approved"),
            (None, Language.EN, "Your entry to Torneo de Navidad has been approved"),
        ],
    )
    async def test_procesa_alert_uses_the_stored_language_else_the_country(
        self, pais, language, cuerpo
    ):
        """
        Given: Una cuenta con ese país y ese idioma guardado (o ninguno) (A1-A3)
        When: Pasa la vuelta con una inscripción aprobada
        Then: El texto, en el idioma guardado; sin él, en el del país
        """
        uow, ana = await _con(pais, language)
        await _una_alerta(uow, ana, MEDIODIA)
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert sender.enviados[0][1].cuerpo == cuerpo

    async def test_procesa_summary_uses_the_stored_language(self):
        """Given una cuenta de España en inglés con dos alertas / Then el resumen, en inglés (A4)."""
        uow, ana = await _con("ES", Language.EN)
        await con_reloj(uow.push_outbox, MEDIODIA).encola(
            [
                AvisoPush.alerta(ana.id, PushReason.INVITED_TO_TOURNAMENT, TORNEO),
                AvisoPush.alerta(ana.id, PushReason.ENROLLMENT_APPROVED, TORNEO),
            ]
        )
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(MEDIODIA)))

        assert [m for _, m in sender.enviados] == [
            MensajePush(4, "You have 2 new updates", "/feed")
        ]


class TestHorasDeSilencio:
    async def test_procesa_alert_sounds_when_it_is_day_in_the_user_zone(self):
        """
        Given: Una cuenta con la zona de México y una alerta a las 23:30 de Madrid (S1)
        When: Pasa la vuelta
        Then: Sale con su texto: en México son las 16:30
        """
        uow, ana = await _con("MX", zona="America/Mexico_City")
        await _una_alerta(uow, ana, NOCHE_EN_MADRID)
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(NOCHE_EN_MADRID)))

        assert [m.es_alerta for _, m in sender.enviados] == [True]
        assert [f.status for f in uow.push_outbox.filas.values()] == [OutboxStatus.SENT]

    async def test_procesa_alert_waits_until_eight_in_the_user_zone(self):
        """
        Given: Una cuenta con la zona de Tokio y una alerta a las 16:00 de Madrid (S2)
        When: Pasa la vuelta (medianoche en Tokio)
        Then: Espera a las 08:00 de Tokio (23:00 UTC) y sale solo el número
        """
        uow, ana = await _con("JP", zona="Asia/Tokyo")
        await _una_alerta(uow, ana, MEDIANOCHE_EN_TOKIO)
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(MEDIANOCHE_EN_TOKIO)))

        (fila,) = uow.push_outbox.filas.values()
        assert (fila.status, fila.due_at, fila.quiet_held) == (
            OutboxStatus.PENDING,
            datetime(2026, 12, 4, 23, 0),
            True,
        )
        assert [m for _, m in sender.enviados] == [MensajePush(4)]

    async def test_procesa_without_zone_uses_madrid(self):
        """
        Given: Una cuenta sin zona y una alerta a las 23:30 de Madrid (S3)
        When: Pasa la vuelta
        Then: Espera a las 08:00 de Madrid (07:00 UTC), como antes
        """
        uow, ana = await _con("MX")
        await _una_alerta(uow, ana, NOCHE_EN_MADRID)
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(NOCHE_EN_MADRID)))

        (fila,) = uow.push_outbox.filas.values()
        assert (fila.status, fila.due_at) == (OutboxStatus.PENDING, datetime(2026, 12, 5, 7, 0))

    async def test_quiet_hours_starting_before_the_send_use_the_user_zone(self):
        """
        Given: Una cuenta con la zona de Tokio y una alerta planeada a las 22:59:59 de
               Tokio, que se envía a las 23:00:01 de Tokio (S4); en Madrid, las 15:00
        When: Pasa la vuelta
        Then: Espera a las 08:00 de Tokio (23:00 UTC) y sale solo el número
        """
        uow, ana = await _con("JP", zona="Asia/Tokyo")
        antes = datetime(2026, 12, 4, 13, 59, 59)
        await _una_alerta(uow, ana, antes)
        sender = SenderFalso()
        reloj = Reloj(antes)
        envio = _envio(uow, sender, reloj)
        lease_id, avisos = await envio.reclama()

        async def de_noche(user_id):
            reloj.ahora = datetime(2026, 12, 4, 14, 0, 1)
            return 4

        envio._numero = type("Numero", (), {"de": staticmethod(de_noche)})()
        await envio.procesa(lease_id, avisos)

        (fila,) = uow.push_outbox.filas.values()
        assert [m.es_alerta for _, m in sender.enviados] == [False]
        assert (fila.status, fila.due_at) == (OutboxStatus.PENDING, datetime(2026, 12, 4, 23, 0))

    async def test_procesa_tee_time_keeps_the_course_time(self):
        """
        Given: Una cuenta con la zona de México y su salida «sábado 9:10» (la hora del
               campo, en los datos) (S5)
        When: Pasa la vuelta de día
        Then: El texto dice 9:10: la zona de la cuenta no la mueve
        """
        uow, ana = await _con("ES", zona="America/Mexico_City")
        datos = {**TORNEO, "round_date": "2026-12-05", "tee_time": "09:10"}
        # Las 12:00 en México (las 19:00 en Madrid)
        de_dia = datetime(2026, 12, 4, 18, 0)
        await con_reloj(uow.push_outbox, de_dia).encola(
            [AvisoPush.alerta(ana.id, PushReason.TEE_TIME_ASSIGNED, datos)]
        )
        sender = SenderFalso()

        await _vuelta(_envio(uow, sender, Reloj(de_dia)))

        assert sender.enviados[0][1].cuerpo == "Tu salida en Torneo de Navidad: sábado 9:10"


async def test_held_alert_keeps_its_eight_and_is_checked_again_in_the_new_zone():
    """
    Given: Una alerta aplazada por el silencio de Tokio (hasta sus 08:00, las 23:00 UTC), y
           la cuenta cambia después a la zona de Madrid (S6)
    When: Pasa la vuelta de las 23:00 UTC (medianoche en Madrid)
    Then: No se recalculó al cambiar; ahora es de noche en Madrid: espera a sus 08:00
          (07:00 UTC) sin sonar
    """
    uow, ana = await _con("JP", zona="Asia/Tokyo")
    await _una_alerta(uow, ana, MEDIANOCHE_EN_TOKIO)
    sender = SenderFalso()
    reloj = Reloj(MEDIANOCHE_EN_TOKIO)
    envio = _envio(uow, sender, reloj)
    await _vuelta(envio)
    (fila,) = uow.push_outbox.filas.values()
    assert fila.due_at == datetime(2026, 12, 4, 23, 0)

    ana.update_preferences(time_zone=TimeZone("Europe/Madrid"))
    reloj.ahora = datetime(2026, 12, 4, 23, 0)
    await _vuelta(envio)

    (fila,) = uow.push_outbox.filas.values()
    assert (fila.status, fila.due_at) == (OutboxStatus.PENDING, datetime(2026, 12, 5, 7, 0))
    # Nada con sonido (el número, igual que el que ya tiene, no se repite)
    assert not any(m.es_alerta for _, m in sender.enviados)
