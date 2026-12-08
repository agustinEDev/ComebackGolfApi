"""
Tests de la entidad AvisoEnCola (ADR-063): reintentos y aplazamientos.

Caso 9 de la tabla (4 dic 2026): reintentos a los 30 s, 2 min y 10 min; descartado al
quinto fallo. Aplazar (silencio, agrupación) no cuenta como fallo.
"""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from src.modules.user.domain.entities.aviso_en_cola import (
    MAXIMO_DE_FALLOS,
    AvisoEnCola,
    OutboxStatus,
)
from src.modules.user.domain.value_objects.aviso_push import PushKind
from src.modules.user.domain.value_objects.user_id import UserId

AHORA = datetime(2026, 12, 4, 12, 0, 0)


def _aviso() -> AvisoEnCola:
    return AvisoEnCola(
        id=uuid4(),
        user_id=UserId.generate(),
        kind=PushKind.BADGE,
        reason=None,
        params={},
        actor_id=None,
        group_key=None,
        created_at=AHORA,
        due_at=AHORA,
    )


class TestAvisoEnCola:
    @pytest.mark.parametrize(
        ("fallos", "espera"),
        [
            (1, timedelta(seconds=30)),
            (2, timedelta(minutes=2)),
            (3, timedelta(minutes=10)),
            (4, timedelta(minutes=10)),
        ],
    )
    def test_fallido_before_the_fifth_waits_its_turn(self, fallos, espera):
        """
        Given: Un aviso que falla `fallos` veces
        When: Se apunta el último fallo
        Then: Sigue pendiente y vuelve a tocar tras su espera
        """
        aviso = _aviso()
        for _ in range(fallos):
            aviso.fallido(AHORA)

        assert aviso.status is OutboxStatus.PENDING
        assert aviso.attempts == fallos
        assert aviso.due_at == AHORA + espera

    def test_fallido_the_fifth_time_drops_it(self):
        """
        Given: Un aviso que ya falló cuatro veces
        When: Falla la quinta
        Then: Se descarta, con su hora de fin
        """
        aviso = _aviso()
        for _ in range(MAXIMO_DE_FALLOS):
            aviso.fallido(AHORA)

        assert MAXIMO_DE_FALLOS == 5
        assert aviso.status is OutboxStatus.DROPPED
        assert aviso.finished_at == AHORA

    def test_aplazado_does_not_count_as_a_failure(self):
        """
        Given: Un aviso aplazado a las 08:00
        When: Se aplaza
        Then: Toca entonces y no suma intento
        """
        aviso = _aviso()
        luego = AHORA + timedelta(hours=8)

        aviso.aplazado(luego)

        assert aviso.due_at == luego
        assert aviso.attempts == 0
        assert aviso.status is OutboxStatus.PENDING

    def test_enviado_leaves_the_queue(self):
        """
        Given: Un aviso pendiente
        When: Se envía
        Then: Queda enviado con su hora de fin
        """
        aviso = _aviso()

        aviso.enviado(AHORA)

        assert aviso.status is OutboxStatus.SENT
        assert aviso.finished_at == AHORA
