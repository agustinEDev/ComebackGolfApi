"""
La tarea de las aperturas de la anotación y de las invitaciones que caducan (ADR-063):
cada minuto, con su propio candado de Postgres; una vuelta que revienta no para las
siguientes, ni una parte la otra; purga una vez por hora. Se arranca en el lifespan con la
misma condición que el envío de avisos.
"""

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from src.config import aperturas_de_la_anotacion as modulo
from src.config.aperturas_de_la_anotacion import (
    CANDADO_DE_LAS_APERTURAS,
    INTERVALO_SEGUNDOS,
    AperturasDeLaAnotacion,
)
from src.config.cierre_de_inscripciones import CANDADO_DEL_CIERRE_DE_INSCRIPCIONES
from src.config.cierre_de_partidas_rapidas import CANDADO_DEL_CIERRE
from src.config.envio_de_avisos import CANDADO_DEL_ENVIO_DE_AVISOS
from src.config.limpieza_de_sesiones import CANDADO_DE_LA_LIMPIEZA
from src.config.refresco_de_handicaps import CANDADO_DEL_VIGILANTE
from src.config.reintento_de_revocaciones import CANDADO_DEL_REINTENTO
from src.modules.competition.application.services.avisa_de_las_aperturas import (
    ResumenDeLasAperturas,
)

RAIZ = Path(__file__).resolve().parents[3]
AHORA = datetime(2026, 12, 5, 5, 1)


class _FinError(Exception):
    """Para salir del bucle en el test."""


class _Fabrica:
    def __init__(self):
        self.kw = {"bind": object()}

    def __call__(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class _Servicio:
    def __init__(self, registro, estado, nombre="", falla=False):
        self.registro, self.estado = registro, estado
        self.nombre, self.falla = nombre, falla

    async def purga(self):
        self.registro.append((f"purga{self.nombre}", self.estado["candado"]))
        return 0

    async def execute(self):
        self.registro.append((f"avisa{self.nombre}", self.estado["candado"]))
        if self.falla:
            raise RuntimeError("se cayó la base")
        if self.nombre:
            return 4
        return ResumenDeLasAperturas(aperturas=1, jugadores=2)


def _tarea(monkeypatch, reloj, falla_la_apertura=False):
    registro, estado = [], {"candado": False}

    async def con_candado(motor, clave, trabajo):
        assert clave == CANDADO_DE_LAS_APERTURAS
        estado["candado"] = True
        try:
            return await trabajo()
        finally:
            estado["candado"] = False

    monkeypatch.setattr(modulo, "con_candado", con_candado)
    tarea = AperturasDeLaAnotacion(_Fabrica(), reloj=reloj)
    monkeypatch.setattr(
        tarea, "_servicio", lambda sesion: _Servicio(registro, estado, falla=falla_la_apertura)
    )
    monkeypatch.setattr(
        tarea, "_caducadas", lambda sesion: _Servicio(registro, estado, "-caducadas")
    )
    return tarea, registro


@pytest.mark.asyncio
async def test_vuelta_works_under_the_lock_and_purges_once_an_hour(monkeypatch):
    """
    Given: Tres vueltas: ahora, al minuto y a la hora
    When: Pasan
    Then: Todo con el candado; avisa en las tres y purga en la primera y en la de la hora
    """
    reloj = {"ahora": AHORA}
    tarea, registro = _tarea(monkeypatch, lambda: reloj["ahora"])

    for desfase in (timedelta(0), timedelta(minutes=1), timedelta(hours=1)):
        reloj["ahora"] = AHORA + desfase
        resumen = await tarea.vuelta()

    assert (resumen.aperturas, resumen.invitados) == (1, 4)
    assert all(con for _, con in registro)
    hechos = [r for r, _ in registro]
    assert (hechos.count("avisa"), hechos.count("avisa-caducadas")) == (3, 3)
    assert (hechos.count("purga"), hechos.count("purga-caducadas")) == (2, 2)


@pytest.mark.asyncio
async def test_a_failing_openings_pass_still_notifies_expired_invitations(monkeypatch):
    """
    Given: La parte de las aperturas revienta
    When: Pasa una vuelta
    Then: Las invitaciones caducadas se avisan igual, en su propia sesión
    """
    tarea, registro = _tarea(monkeypatch, lambda: AHORA, falla_la_apertura=True)

    resumen = await tarea.vuelta()

    assert "avisa-caducadas" in [r for r, _ in registro]
    assert (resumen.aperturas, resumen.invitados) == (0, 4)


@pytest.mark.asyncio
async def test_vuelta_with_the_lock_taken_is_skipped(monkeypatch):
    """Given otro proceso con el candado / When pasa una vuelta / Then None."""

    async def con_candado(motor, clave, trabajo):
        return None

    monkeypatch.setattr(modulo, "con_candado", con_candado)

    assert await AperturasDeLaAnotacion(_Fabrica()).vuelta() is None


@pytest.mark.asyncio
async def test_vigilar_every_minute_survives_a_failing_round(monkeypatch):
    """Given una vuelta que revienta / When vigila / Then espera un minuto y sigue."""
    vueltas: list[int] = []
    esperas: list[float] = []

    async def vuelta(self):
        vueltas.append(1)
        if len(vueltas) == 1:
            raise RuntimeError("se cayó la base")

    async def esperar(segundos):
        esperas.append(segundos)
        if len(esperas) >= 2:
            raise _FinError()

    monkeypatch.setattr(AperturasDeLaAnotacion, "vuelta", vuelta)

    with pytest.raises(_FinError):
        await AperturasDeLaAnotacion(_Fabrica(), esperar=esperar).vigilar()

    assert len(vueltas) == 2
    assert esperas == [INTERVALO_SEGUNDOS, INTERVALO_SEGUNDOS] == [60, 60]


def test_its_lock_is_its_own():
    """Given los candados de las tareas / Then el de las aperturas es otro."""
    otros = {
        CANDADO_DEL_CIERRE,
        CANDADO_DE_LA_LIMPIEZA,
        CANDADO_DEL_REINTENTO,
        CANDADO_DEL_CIERRE_DE_INSCRIPCIONES,
        CANDADO_DEL_VIGILANTE,
        CANDADO_DEL_ENVIO_DE_AVISOS,
    }
    assert CANDADO_DE_LAS_APERTURAS not in otros


def test_the_lifespan_starts_it_with_the_push_condition():
    """Given main.py / Then la arranca dentro de la condición del envío de avisos."""
    texto = (RAIZ / "main.py").read_text()
    envio = texto.index("if envio_activado(os.environ, settings.PUSH):")
    aperturas = texto.index("AperturasDeLaAnotacion(async_session_maker).vigilar()")
    siguiente = texto.index("if cierre_de_inscripciones_activado(os.environ):")

    assert envio < aperturas < siguiente
