"""
El aviso silencioso de las aperturas de la anotación (ADR-063, decisión del 4 dic 2026).

    #   la ronda                                       | la vuelta
    ----|---------------------------------------------|--------------------------------
    O1  de mañana (6:00 en Madrid), a las 6:01        | BADGE a sus jugadores, marcada
    O2  la misma, otra vuelta                         | nada (ya avisada)
    O3  a las 5:59                                    | nada (aún no abre)
    O4  franja con primera salida a las 9:00          | a las 8:59 nada; a las 9:00 sí
    O5  de mañana, o sin zona del campo               | nada
    O6  cambia de día y vuelve a abrir                | se avisa otra vez (otra apertura)
"""

from datetime import date, datetime, time
from unittest.mock import MagicMock

import pytest

from src.modules.competition.application.services.avisa_de_las_aperturas import (
    AvisaDeLasAperturas,
)
from src.modules.competition.domain.entities.partida import Partida
from src.modules.competition.domain.value_objects.hoja_de_salidas import HojaDeSalidas
from src.modules.competition.domain.value_objects.session_type import SessionType
from src.modules.user.domain.value_objects.aviso_push import PushKind
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio

HOY = date(2026, 12, 5)
CAMPO = "campo-1"
ANA, LUIS, EVA = UserId.generate(), UserId.generate(), UserId.generate()


def _ronda(dia=HOY, hoja=None, campo=CAMPO):
    ronda = MagicMock()
    ronda.id = f"r-{dia}-{hoja is not None}"
    ronda.round_date = dia
    ronda.session_type = SessionType.MORNING
    ronda.hoja_de_salidas = hoja
    ronda.golf_course_id = campo
    return ronda


class Aperturas:
    def __init__(self, *rondas):
        self.rondas = list(rondas)
        self.marcas: set = set()

    async def rondas_entre(self, desde, hasta):
        return [r for r in self.rondas if desde <= r.round_date <= hasta]

    async def marca(self, aperturas, ahora):
        self.llamadas_a_marca = getattr(self, "llamadas_a_marca", 0) + 1
        nuevas = {a for a in aperturas if a not in self.marcas}
        self.marcas |= nuevas
        return nuevas

    async def purga(self, antes):
        return 0


class Zonas:
    def __init__(self, zona="Europe/Madrid"):
        self.zona = zona

    async def for_courses(self, campos):
        return dict.fromkeys(campos, self.zona)


class Uow:
    def __init__(self):
        partido = MagicMock()
        partido.team_a_players = [MagicMock(user_id=ANA)]
        partido.team_b_players = [MagicMock(user_id=LUIS)]
        partida = MagicMock(spec=Partida, user_ids=[LUIS, EVA])
        self.matches = MagicMock()
        self.partidas = MagicMock()

        async def partidos(_):
            return [partido]

        async def partidas_(_):
            return [partida]

        self.matches.find_by_round = partidos
        self.partidas.de_la_franja = partidas_

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class Buzon:
    def __init__(self):
        self.avisos = []
        self.llamadas = 0

    async def encola(self, avisos):
        self.llamadas += 1
        self.avisos.extend(avisos)
        return len(avisos)

    async def traslada_origenes(self, de_a):
        return None


def _vuelta(aperturas, buzon, utc: datetime, zonas=None):
    return AvisaDeLasAperturas(
        Uow(), aperturas, zonas or Zonas(), buzon, reloj=lambda: utc
    ).execute()


class TestAvisaDeLasAperturas:
    async def test_open_morning_round_badges_its_players_once(self):
        """
        Given: Una ronda de mañana hoy (6:00 en Madrid = 5:00 UTC) (O1, O2)
        When: Pasa la vuelta a las 6:01 y otra a las 6:02
        Then: La primera encola un BADGE por jugador (partidos y partidas, sin repetir);
              la segunda, nada
        """
        aperturas, buzon = Aperturas(_ronda()), Buzon()

        resumen = await _vuelta(aperturas, buzon, datetime(2026, 12, 5, 5, 1))
        await _vuelta(aperturas, buzon, datetime(2026, 12, 5, 5, 2))

        assert {(a.user_id, a.kind) for a in buzon.avisos} == {
            (ANA, PushKind.BADGE),
            (LUIS, PushKind.BADGE),
            (EVA, PushKind.BADGE),
        }
        assert len(buzon.avisos) == 3
        assert (resumen.aperturas, resumen.jugadores) == (1, 3)

    async def test_before_opening_nothing(self):
        """O3. Given la ronda de mañana / When pasa a las 5:59 de Madrid / Then nada."""
        aperturas, buzon = Aperturas(_ronda()), Buzon()

        await _vuelta(aperturas, buzon, datetime(2026, 12, 5, 4, 59))

        assert buzon.avisos == []
        assert aperturas.marcas == set()

    async def test_tee_sheet_opens_at_its_first_tee_time(self):
        """
        Given: Una franja con su primera salida a las 9:00 (O4)
        When: Pasa a las 8:59 y a las 9:00 de Madrid
        Then: Nada a las 8:59; a las 9:00, sus avisos
        """
        hoja = HojaDeSalidas(time(9), time(10), 5, 4)
        aperturas, buzon = Aperturas(_ronda(hoja=hoja)), Buzon()

        await _vuelta(aperturas, buzon, datetime(2026, 12, 5, 7, 59))
        assert buzon.avisos == []
        await _vuelta(aperturas, buzon, datetime(2026, 12, 5, 8, 0))
        assert buzon.avisos

    @pytest.mark.parametrize(("dia", "zona"), [(date(2026, 12, 6), "Europe/Madrid"), (HOY, None)])
    async def test_tomorrow_or_without_zone_nothing(self, dia, zona):
        """O5. Given una ronda de mañana, o sin zona del campo / When pasa / Then nada."""
        aperturas, buzon = Aperturas(_ronda(dia=dia)), Buzon()

        await _vuelta(aperturas, buzon, datetime(2026, 12, 5, 11, 0), Zonas(zona))

        assert buzon.avisos == []

    async def test_a_new_opening_time_is_notified_again(self):
        """
        Given: Una ronda ya avisada que se mueve al día siguiente (O6)
        When: Llega su nueva hora de apertura
        Then: Se avisa otra vez: es otra apertura
        """
        ronda = _ronda()
        aperturas, buzon = Aperturas(ronda), Buzon()
        await _vuelta(aperturas, buzon, datetime(2026, 12, 5, 5, 1))

        ronda.round_date = date(2026, 12, 6)
        await _vuelta(aperturas, buzon, datetime(2026, 12, 6, 5, 1))

        assert len(buzon.avisos) == 6


async def test_several_openings_in_one_pass_are_enqueued_once():
    """
    Given: Dos rondas que abren a la vez (mañana y franja a las 6:00)
    When: Pasa la vuelta
    Then: Un solo encolado con todos sus jugadores, sin repetir: las filas de la cola se
          toman siempre en el mismo orden (sin riesgo de interbloqueo)
    """
    hoja = HojaDeSalidas(time(6), time(7), 5, 4)
    aperturas, buzon = Aperturas(_ronda(), _ronda(hoja=hoja)), Buzon()

    resumen = await _vuelta(aperturas, buzon, datetime(2026, 12, 5, 5, 1))

    assert buzon.llamadas == 1
    assert aperturas.llamadas_a_marca == 1
    assert sorted(str(a.user_id.value) for a in buzon.avisos) == sorted(
        str(u.value) for u in (ANA, LUIS, EVA)
    )
    assert (resumen.aperturas, resumen.jugadores) == (2, 3)
