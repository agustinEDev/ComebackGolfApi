"""
Tests de las horas de silencio (caso 12 de la tabla del 4 dic 2026): de 23:00 a 08:00
en la hora del usuario.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from src.modules.user.domain.services.horas_de_silencio import en_silencio, fin_del_silencio

MADRID = ZoneInfo("Europe/Madrid")


class TestHorasDeSilencio:
    @pytest.mark.parametrize(
        ("utc", "callado"),
        [
            # Invierno en Madrid: UTC+1
            (datetime(2026, 12, 4, 21, 59), False),  # 22:59
            (datetime(2026, 12, 4, 22, 0), True),  # 23:00
            (datetime(2026, 12, 5, 3, 0), True),  # 04:00
            (datetime(2026, 12, 5, 6, 59), True),  # 07:59
            (datetime(2026, 12, 5, 7, 0), False),  # 08:00
            # Verano: UTC+2
            (datetime(2026, 7, 1, 21, 0), True),  # 23:00
            (datetime(2026, 7, 1, 6, 0), False),  # 08:00
        ],
    )
    def test_en_silencio_at_local_hour_says_it(self, utc, callado):
        """
        Given: Un instante en UTC
        When: Se mira en la hora de Madrid
        Then: Callado de 23:00 a 07:59, no fuera
        """
        assert en_silencio(utc, MADRID) is callado

    def test_fin_del_silencio_before_midnight_is_next_morning(self):
        """
        Given: Las 23:30 de Madrid
        When: Se pide el fin del silencio
        Then: Las 08:00 del día siguiente, en UTC (07:00 en invierno)
        """
        assert fin_del_silencio(datetime(2026, 12, 4, 22, 30), MADRID) == datetime(
            2026, 12, 5, 7, 0
        )

    def test_fin_del_silencio_after_midnight_is_the_same_morning(self):
        """
        Given: Las 03:00 de Madrid
        When: Se pide el fin del silencio
        Then: Las 08:00 de esa misma mañana
        """
        assert fin_del_silencio(datetime(2026, 12, 5, 2, 0), MADRID) == datetime(2026, 12, 5, 7, 0)

    def test_fin_del_silencio_across_a_clock_change_keeps_eight_local(self):
        """
        Given: La noche del cambio de hora de octubre (a las 03:00 vuelven a ser las 02:00)
        When: Se pide el fin del silencio desde las 23:30
        Then: Las 08:00 locales, que ya son UTC+1
        """
        assert fin_del_silencio(datetime(2026, 10, 24, 21, 30), MADRID) == datetime(
            2026, 10, 25, 7, 0
        )

    def test_fin_del_silencio_in_another_zone_uses_it(self):
        """
        Given: Un usuario en Nueva York a las 23:30 de allí
        When: Se pide el fin del silencio
        Then: Las 08:00 de Nueva York (13:00 UTC en invierno)
        """
        nueva_york = ZoneInfo("America/New_York")
        assert fin_del_silencio(datetime(2026, 12, 5, 4, 30), nueva_york) == datetime(
            2026, 12, 5, 13, 0
        )
