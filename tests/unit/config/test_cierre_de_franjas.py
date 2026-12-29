"""
El cierre de las partidas de stroke play que nadie termina, como tarea del
proceso (28 dic 2026).

| Situación                                  | Qué pasa                                        |
|--------------------------------------------|-------------------------------------------------|
| cada hora                                  | una vuelta, y espera una hora                   |
| una vuelta que revienta                    | la siguiente se hace igual                      |
| la app se apaga                            | la tarea se cancela, sin tragárselo             |
| en los tests (TESTING=true)                | apagado; en PRO y en el Kind, encendido         |
| otro proceso con el candado                | no hace la vuelta                               |
| su candado                                 | distinto del de las demás tareas                |
| una vuelta que cierra algo                 | lo dice en el registro; si no, calla            |
| el lifespan                                | la arranca con su condición                     |
"""

import asyncio
import logging
from pathlib import Path

import pytest

from src.config import cierre_de_franjas as modulo
from src.config.aperturas_de_la_anotacion import CANDADO_DE_LAS_APERTURAS
from src.config.cierre_de_franjas import (
    CANDADO_DEL_CIERRE_DE_FRANJAS,
    INTERVALO_SEGUNDOS,
    CierreDeFranjas,
    cierre_de_franjas_activado,
)
from src.config.cierre_de_inscripciones import CANDADO_DEL_CIERRE_DE_INSCRIPCIONES
from src.config.cierre_de_partidas_rapidas import CANDADO_DEL_CIERRE
from src.config.envio_de_avisos import CANDADO_DEL_ENVIO_DE_AVISOS
from src.config.limpieza_de_sesiones import CANDADO_DE_LA_LIMPIEZA
from src.config.refresco_de_handicaps import CANDADO_DEL_VIGILANTE
from src.config.reintento_de_revocaciones import CANDADO_DEL_REINTENTO
from src.modules.competition.application.use_cases.cerrar_franjas_pasadas_de_plazo_use_case import (
    ClosedTeeWindows,
)

RAIZ = Path(__file__).resolve().parents[3]


class _FinError(Exception):
    """Para salir del bucle en el test."""


class _Esperas:
    def __init__(self, vueltas: int):
        self.esperas: list[float] = []
        self._vueltas = vueltas

    async def __call__(self, segundos: float) -> None:
        self.esperas.append(segundos)
        if len(self.esperas) >= self._vueltas:
            raise _FinError()


class _Fabrica:
    def __init__(self):
        self.kw = {"bind": object()}


@pytest.mark.asyncio
async def test_cada_hora_una_vuelta_y_una_que_revienta_no_para_las_demas(monkeypatch):
    """
    Given una primera vuelta que revienta
    When la tarea vigila
    Then espera una hora y hace la segunda igual
    """
    vueltas: list[int] = []

    async def vuelta(self):
        vueltas.append(1)
        if len(vueltas) == 1:
            raise RuntimeError("se cayó la base")

    monkeypatch.setattr(CierreDeFranjas, "vuelta", vuelta)
    esperas = _Esperas(vueltas=2)

    with pytest.raises(_FinError):
        await CierreDeFranjas(_Fabrica(), esperar=esperas).vigilar()

    assert len(vueltas) == 2
    assert esperas.esperas == [INTERVALO_SEGUNDOS, INTERVALO_SEGUNDOS]
    assert INTERVALO_SEGUNDOS == 60 * 60


@pytest.mark.asyncio
async def test_al_apagarse_la_app_la_tarea_se_cancela(monkeypatch):
    """Given la app apagándose / When se cancela la vuelta / Then se propaga."""

    async def vuelta(self):
        raise asyncio.CancelledError()

    monkeypatch.setattr(CierreDeFranjas, "vuelta", vuelta)

    with pytest.raises(asyncio.CancelledError):
        await CierreDeFranjas(_Fabrica(), esperar=_Esperas(vueltas=5)).vigilar()


@pytest.mark.parametrize(
    ("entorno", "encendido"),
    [
        ({}, True),
        ({"TESTING": "false"}, True),
        ({"TESTING": "true"}, False),
        ({"TESTING": "TRUE"}, False),
    ],
)
def test_apagado_solo_en_los_tests(entorno, encendido):
    """Given el entorno / Then encendido salvo con TESTING=true."""
    assert cierre_de_franjas_activado(entorno) is encendido


@pytest.mark.asyncio
async def test_con_el_candado_de_otro_no_hace_la_vuelta(monkeypatch):
    """Given otro proceso con el candado / When toca la vuelta / Then None, sin cerrar nada."""
    pedidos: list[int] = []

    async def con_candado(motor, clave, trabajo):
        pedidos.append(clave)

    async def cierra(self):
        raise AssertionError("no debía cerrar nada")

    monkeypatch.setattr(modulo, "con_candado", con_candado)
    monkeypatch.setattr(CierreDeFranjas, "_cierra", cierra)

    assert await CierreDeFranjas(_Fabrica()).vuelta() is None
    assert pedidos == [CANDADO_DEL_CIERRE_DE_FRANJAS]


def test_su_candado_es_suyo():
    """Given los candados de las tareas / Then el del cierre de franjas es otro."""
    assert CANDADO_DEL_CIERRE_DE_FRANJAS not in (
        CANDADO_DEL_CIERRE,
        CANDADO_DEL_VIGILANTE,
        CANDADO_DEL_CIERRE_DE_INSCRIPCIONES,
        CANDADO_DE_LAS_APERTURAS,
        CANDADO_DEL_ENVIO_DE_AVISOS,
        CANDADO_DE_LA_LIMPIEZA,
        CANDADO_DEL_REINTENTO,
    )


@pytest.mark.parametrize(
    ("resumen", "lo_dice"),
    [
        (ClosedTeeWindows(windows=1, groups=2), True),
        (ClosedTeeWindows(failed=1), True),
        (ClosedTeeWindows(), False),
        (None, False),
    ],
)
@pytest.mark.asyncio
async def test_solo_habla_si_cerro_o_fallo_algo(monkeypatch, caplog, resumen, lo_dice):
    """Given una vuelta / Then lo apunta en el registro solo si hizo algo."""

    async def vuelta(self):
        return resumen

    monkeypatch.setattr(CierreDeFranjas, "vuelta", vuelta)

    with caplog.at_level(logging.INFO), pytest.raises(_FinError):
        await CierreDeFranjas(_Fabrica(), esperar=_Esperas(vueltas=1)).vigilar()

    dichos = [r.getMessage() for r in caplog.records if "Tee groups closed" in r.getMessage()]
    assert bool(dichos) is lo_dice
    if resumen and resumen.groups:
        assert dichos == ["Tee groups closed on their own: 2 groups in 1 windows, 0 failed"]


def test_the_lifespan_starts_it_with_its_own_condition():
    """Given main.py / Then la arranca dentro de su condición."""
    texto = (RAIZ / "main.py").read_text()
    condicion = texto.index("if cierre_de_franjas_activado(os.environ):")
    tarea = texto.index("CierreDeFranjas(async_session_maker).vigilar()")

    assert condicion < tarea
    assert texto[condicion:tarea].count("\n") == 1
