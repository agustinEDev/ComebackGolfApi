"""
La tarea del reintento de las revocaciones de Apple (ADR-060, PR 7a), como la limpieza de
sesiones: cada minuto, con su propio candado de Postgres, una vuelta que revienta no para
las siguientes, y con Apple apagado no hace nada. Se arranca con las demás en el lifespan.
"""

import asyncio
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src.config import reintento_de_revocaciones as modulo
from src.config.cierre_de_inscripciones import CANDADO_DEL_CIERRE_DE_INSCRIPCIONES
from src.config.cierre_de_partidas_rapidas import CANDADO_DEL_CIERRE
from src.config.limpieza_de_sesiones import CANDADO_DE_LA_LIMPIEZA
from src.config.refresco_de_handicaps import CANDADO_DEL_VIGILANTE
from src.config.reintento_de_revocaciones import (
    CANDADO_DEL_REINTENTO,
    INTERVALO_SEGUNDOS,
    ReintentoDeRevocaciones,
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


def _encendido():
    return MagicMock(), MagicMock()


@pytest.mark.asyncio
async def test_every_minute_a_round_and_a_failing_one_does_not_stop_the_next(monkeypatch):
    """
    Given: Una primera vuelta que revienta
    When: La tarea vigila
    Then: Espera un minuto y hace la segunda igual
    """
    vueltas: list[int] = []

    async def vuelta(self):
        vueltas.append(1)
        if len(vueltas) == 1:
            raise RuntimeError("se cayó la base")

    monkeypatch.setattr(ReintentoDeRevocaciones, "vuelta", vuelta)
    esperas = _Esperas(vueltas=2)

    with pytest.raises(_FinError):
        await ReintentoDeRevocaciones(_Fabrica(), _encendido, esperar=esperas).vigilar()

    assert len(vueltas) == 2
    assert esperas.esperas == [INTERVALO_SEGUNDOS, INTERVALO_SEGUNDOS]
    assert INTERVALO_SEGUNDOS == 60


@pytest.mark.asyncio
async def test_on_shutdown_the_task_is_cancelled(monkeypatch):
    """Given la app apagándose / When se cancela la vuelta / Then se propaga."""

    async def vuelta(self):
        raise asyncio.CancelledError()

    monkeypatch.setattr(ReintentoDeRevocaciones, "vuelta", vuelta)

    with pytest.raises(asyncio.CancelledError):
        await ReintentoDeRevocaciones(_Fabrica(), _encendido, esperar=_Esperas(5)).vigilar()


@pytest.mark.asyncio
async def test_with_apple_disabled_the_round_does_nothing(monkeypatch):
    """
    Given: Apple apagado (sin servicio ni cifrado)
    When: Toca la vuelta
    Then: None, sin pedir el candado
    """

    async def con_candado(motor, clave, trabajo):
        raise AssertionError("no debía pedir el candado")

    monkeypatch.setattr(modulo, "con_candado", con_candado)

    assert await ReintentoDeRevocaciones(_Fabrica(), lambda: (None, None)).vuelta() is None


@pytest.mark.asyncio
async def test_with_the_lock_taken_by_another_process_the_round_is_skipped(monkeypatch):
    """
    Given: Otro proceso con el candado
    When: Toca la vuelta
    Then: None, y el candado pedido es el suyo
    """
    pedidos: list[int] = []

    async def con_candado(motor, clave, trabajo):
        pedidos.append(clave)

    monkeypatch.setattr(modulo, "con_candado", con_candado)

    assert await ReintentoDeRevocaciones(_Fabrica(), _encendido).vuelta() is None
    assert pedidos == [CANDADO_DEL_REINTENTO]


def test_its_lock_is_its_own():
    """Given los candados de las tareas / Then el del reintento es otro."""
    assert CANDADO_DEL_REINTENTO not in (
        CANDADO_DE_LA_LIMPIEZA,
        CANDADO_DEL_CIERRE,
        CANDADO_DEL_CIERRE_DE_INSCRIPCIONES,
        CANDADO_DEL_VIGILANTE,
    )


def test_the_lifespan_starts_it_with_the_other_periodic_tasks():
    """
    Given: main.py
    When: Se mira el lifespan
    Then: Arranca el reintento junto a la limpieza de sesiones (PRO y Kind, no en los tests)
    """
    texto = (RAIZ / "main.py").read_text()
    limpieza = texto.index("LimpiezaDeSesiones(async_session_maker).vigilar()")
    reintento = texto.index("ReintentoDeRevocaciones(async_session_maker, piezas_de_apple)")

    assert 0 < reintento - limpieza < 400
