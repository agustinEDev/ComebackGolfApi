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
    reintento_activado,
)
from src.modules.user.application.services.borrado_por_apple import RepasoDeLasPendientes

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


@pytest.mark.parametrize(
    ("entorno", "apple", "encendido"),
    [
        ({}, True, True),
        ({"TESTING": "false"}, True, True),
        ({"TESTING": "true"}, True, False),
        ({}, False, False),
    ],
)
def test_reintento_activado_needs_apple_and_not_tests(entorno, apple, encendido):
    """Given el entorno y Apple / Then encendido solo con Apple y fuera de los tests (L3)."""
    assert reintento_activado(entorno, apple) is encendido


def test_the_lifespan_starts_it_with_its_own_condition():
    """
    Given: main.py
    When: Se mira el lifespan
    Then: El reintento arranca bajo `reintento_activado`, no dentro del cierre de partidas
    """
    texto = (RAIZ / "main.py").read_text()
    condicion = texto.index("if reintento_activado(os.environ, settings.apple_habilitado):")
    arranque = texto.index("ReintentoDeRevocaciones(async_session_maker, piezas_de_apple)")
    # Lo que va entre su condición y su arranque es solo eso: ningún otro `if` lo envuelve
    assert 0 < arranque - condicion < 300
    assert "if " not in texto[condicion + 3 : arranque]


class _Servicio:
    """El servicio del reintento, simulado: apunta en qué orden y con qué candado."""

    def __init__(self, registro, agotadas=0):
        self.registro = registro
        self.agotadas = agotadas

    async def reclama(self):
        self.registro.append(("reclama", estado["con_candado"]))
        return ["r1"]

    async def purga_las_agotadas(self):
        self.registro.append(("purga", estado["con_candado"]))
        return 0

    async def cuenta_las_agotadas(self):
        return self.agotadas

    async def procesa(self, reclamadas):
        self.registro.append(("procesa", estado["con_candado"]))
        return modulo.ResumenDeLaVuelta(revocadas=len(reclamadas))


estado = {"con_candado": False}


class _FabricaDeSesiones(_Fabrica):
    def __call__(self):
        return _SesionFalsa()


class _SesionFalsa:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False


def _con_candado_falso():
    async def con_candado(motor, clave, trabajo):
        estado["con_candado"] = True
        try:
            return await trabajo()
        finally:
            estado["con_candado"] = False

    return con_candado


@pytest.mark.asyncio
async def test_apple_is_called_after_releasing_the_lock(monkeypatch):
    """
    Given: Una vuelta con Apple encendido
    When: Se hace
    Then: Purga y luego reclama con el candado; procesa (llama a Apple) ya sin él (M3)
    """
    registro: list = []
    monkeypatch.setattr(modulo, "con_candado", _con_candado_falso())
    monkeypatch.setattr(modulo, "ReintentaLasRevocaciones", lambda *a, **k: _Servicio(registro))

    resumen = await ReintentoDeRevocaciones(_FabricaDeSesiones(), _encendido).vuelta()

    assert registro == [("purga", True), ("reclama", True), ("procesa", False)]
    assert resumen.revocadas == 1


@pytest.mark.asyncio
async def test_the_exhausted_count_goes_to_sentry_once_a_day_and_only_if_any(monkeypatch):
    """
    Given: Tres vueltas el mismo día y una al día siguiente, con 4 agotadas
    When: Se hacen
    Then: Un aviso con el número el primer día y otro el segundo; con 0, ninguno (L2)
    """
    from datetime import datetime

    avisos: list[int] = []
    agotadas = {"n": 4}
    monkeypatch.setattr(modulo, "con_candado", _con_candado_falso())
    monkeypatch.setattr(
        modulo,
        "ReintentaLasRevocaciones",
        lambda *a, **k: _Servicio([], agotadas=agotadas["n"]),
    )
    dia = {"hoy": datetime(2026, 12, 3, 10)}
    tarea = ReintentoDeRevocaciones(
        _FabricaDeSesiones(), _encendido, avisa=avisos.append, reloj=lambda: dia["hoy"]
    )

    for _ in range(3):
        await tarea.vuelta()
    dia["hoy"] = datetime(2026, 12, 4, 10)
    await tarea.vuelta()
    agotadas["n"] = 0
    dia["hoy"] = datetime(2026, 12, 5, 10)
    await tarea.vuelta()

    assert avisos == [4, 4]


def test_the_sentry_warning_carries_only_the_count(monkeypatch):
    """Given 3 agotadas / When se avisa / Then un aviso (warning) con el número y nada más."""
    llamadas = []
    monkeypatch.setattr(
        modulo.sentry_sdk, "capture_message", lambda texto, level: llamadas.append((texto, level))
    )

    modulo.avisa_a_sentry(3)

    assert llamadas == [("Apple revocations given up and still queued: 3", "warning")]


class _ServicioQueFalla(_Servicio):
    """Purga y cuenta fallan; reclama y procesa, bien."""

    async def purga_las_agotadas(self):
        self.registro.append(("purga", estado["con_candado"]))
        raise RuntimeError("purge failed")

    async def cuenta_las_agotadas(self):
        self.registro.append(("cuenta", estado["con_candado"]))
        raise RuntimeError("count failed")


@pytest.mark.asyncio
async def test_purge_and_count_failing_never_stop_the_batch(monkeypatch):
    """
    Given: La purga y la cuenta de agotadas que fallan
    When: Una vuelta
    Then: Van antes de reclamar; la tanda se reclama y se procesa igual
    """
    registro: list = []
    monkeypatch.setattr(modulo, "con_candado", _con_candado_falso())
    monkeypatch.setattr(
        modulo, "ReintentaLasRevocaciones", lambda *a, **k: _ServicioQueFalla(registro)
    )

    resumen = await ReintentoDeRevocaciones(_FabricaDeSesiones(), _encendido).vuelta()

    assert [paso for paso, _ in registro] == ["purga", "cuenta", "reclama", "procesa"]
    assert resumen.revocadas == 1


@pytest.mark.asyncio
async def test_a_failed_count_is_retried_the_same_day(monkeypatch):
    """
    Given: La cuenta de agotadas falla en la primera vuelta del día y va bien en la segunda
    When: Dos vueltas el mismo día
    Then: El aviso sale en la segunda (el día no se dio por avisado sin contar)
    """
    from datetime import datetime

    avisos: list[int] = []
    llamadas = {"n": 0}

    class _Cuenta(_Servicio):
        async def cuenta_las_agotadas(self):
            llamadas["n"] += 1
            if llamadas["n"] == 1:
                raise RuntimeError("count failed")
            return 2

    monkeypatch.setattr(modulo, "con_candado", _con_candado_falso())
    monkeypatch.setattr(modulo, "ReintentaLasRevocaciones", lambda *a, **k: _Cuenta([]))
    tarea = ReintentoDeRevocaciones(
        _FabricaDeSesiones(),
        _encendido,
        avisa=avisos.append,
        reloj=lambda: datetime(2026, 12, 3, 10),
    )

    await tarea.vuelta()
    await tarea.vuelta()
    await tarea.vuelta()

    assert avisos == [2]


@pytest.mark.asyncio
async def test_a_failing_sentry_notice_does_not_stop_the_batch_and_is_retried(monkeypatch):
    """
    Given: 3 agotadas y el aviso a Sentry que falla la primera vez
    When: Dos vueltas el mismo día
    Then: La primera reclama y procesa igual; el aviso se repite en la segunda (el día solo
          se da por avisado cuando el aviso sale), y ya no en una tercera
    """
    from datetime import datetime

    registro: list = []
    avisos: list[int] = []

    def avisa(n: int) -> None:
        avisos.append(n)
        if len(avisos) == 1:
            raise RuntimeError("sentry down")

    monkeypatch.setattr(modulo, "con_candado", _con_candado_falso())
    monkeypatch.setattr(
        modulo, "ReintentaLasRevocaciones", lambda *a, **k: _Servicio(registro, agotadas=3)
    )
    tarea = ReintentoDeRevocaciones(
        _FabricaDeSesiones(), _encendido, avisa=avisa, reloj=lambda: datetime(2026, 12, 3, 10)
    )

    primera = await tarea.vuelta()
    await tarea.vuelta()
    await tarea.vuelta()

    assert primera.revocadas == 1
    assert ("procesa", False) in registro
    assert avisos == [3, 3]


@pytest.mark.asyncio
async def test_a_zero_count_marks_the_day_without_notice(monkeypatch):
    """
    Given: Ninguna agotada
    When: Dos vueltas el mismo día
    Then: Ningún aviso, y la cuenta se hace una sola vez (el día queda dado por avisado)
    """
    from datetime import datetime

    cuentas = {"n": 0}

    class _Cero(_Servicio):
        async def cuenta_las_agotadas(self):
            cuentas["n"] += 1
            return 0

    monkeypatch.setattr(modulo, "con_candado", _con_candado_falso())
    monkeypatch.setattr(modulo, "ReintentaLasRevocaciones", lambda *a, **k: _Cero([]))
    avisos: list[int] = []
    tarea = ReintentoDeRevocaciones(
        _FabricaDeSesiones(), _encendido, avisa=avisos.append, reloj=lambda: datetime(2026, 12, 3)
    )

    await tarea.vuelta()
    await tarea.vuelta()

    assert avisos == [] and cuentas["n"] == 1


def _tarea_con_reloj(borra, avisos=None):
    """Una tarea con el reloj en la mano, los borrados pendientes y el aviso de los fallidos."""
    from datetime import datetime

    reloj = {"ahora": datetime(2026, 12, 3, 10)}
    tarea = ReintentoDeRevocaciones(
        _FabricaDeSesiones(),
        _encendido,
        reloj=lambda: reloj["ahora"],
        borra_pendientes=borra,
        avisa_de_pendientes=(avisos.append if avisos is not None else lambda _n: None),
    )
    return tarea, reloj


@pytest.mark.asyncio
async def test_pending_apple_deletions_run_once_a_day_and_a_failure_is_retried(monkeypatch):
    """
    Given: Vueltas del mismo día y del siguiente; el primer repaso de los borrados
           pendientes de Apple (ADR-062) revienta
    When: Se hacen
    Then: No se repite hasta pasados 5 minutos; entonces sí, y hecho, ya no ese día; al día
          siguiente, otra vez. Y va tras procesar la tanda, sin el candado
    """
    from datetime import timedelta

    repasos: list[bool] = []

    async def borra():
        repasos.append(estado["con_candado"])
        if len(repasos) == 1:
            raise RuntimeError("se cayó la base")
        return RepasoDeLasPendientes(borradas=1)

    monkeypatch.setattr(modulo, "con_candado", _con_candado_falso())
    monkeypatch.setattr(modulo, "ReintentaLasRevocaciones", lambda *a, **k: _Servicio([]))
    tarea, reloj = _tarea_con_reloj(borra)

    await tarea.vuelta()
    reloj["ahora"] += timedelta(minutes=4)
    await tarea.vuelta()
    assert len(repasos) == 1
    reloj["ahora"] += timedelta(minutes=1)
    await tarea.vuelta()
    reloj["ahora"] += timedelta(minutes=30)
    await tarea.vuelta()
    assert len(repasos) == 2
    reloj["ahora"] += timedelta(days=1)
    await tarea.vuelta()

    assert repasos == [False, False, False]


@pytest.mark.asyncio
async def test_pending_apple_deletions_are_skipped_with_apple_off_or_the_lock_taken(monkeypatch):
    """Given Apple apagado, u otro proceso con el candado / When la vuelta / Then no se repasa."""
    repasos: list[int] = []

    async def borra():
        repasos.append(1)
        return RepasoDeLasPendientes()

    async def ocupado(motor, clave, trabajo):
        return None

    monkeypatch.setattr(modulo, "con_candado", ocupado)

    await ReintentoDeRevocaciones(
        _FabricaDeSesiones(), lambda: (None, None), borra_pendientes=borra
    ).vuelta()
    await ReintentoDeRevocaciones(_FabricaDeSesiones(), _encendido, borra_pendientes=borra).vuelta()

    assert repasos == []


@pytest.mark.asyncio
async def test_a_pending_account_failing_for_good_is_tried_3_times_then_reported(monkeypatch):
    """
    Given: Una cuenta pendiente que falla siempre
    When: Vueltas cada minuto durante todo el día
    Then: Tres repasos (al empezar, a los 5 y a los 30 minutos más), y no más ese día; un
          aviso a Sentry con cuántas fallaron; al día siguiente, otra vez
    """
    from datetime import timedelta

    repasos: list[int] = []
    avisos: list[int | None] = []

    async def borra():
        repasos.append(1)
        return RepasoDeLasPendientes(borradas=0, fallidas=1)

    monkeypatch.setattr(modulo, "con_candado", _con_candado_falso())
    monkeypatch.setattr(modulo, "ReintentaLasRevocaciones", lambda *a, **k: _Servicio([]))
    tarea, reloj = _tarea_con_reloj(borra, avisos)

    for _ in range(120):
        await tarea.vuelta()
        reloj["ahora"] += timedelta(minutes=1)

    assert len(repasos) == 3 and avisos == [1]
    assert modulo.REPASOS_POR_DIA == 3
    reloj["ahora"] += timedelta(days=1)
    await tarea.vuelta()
    assert len(repasos) == 4


@pytest.mark.asyncio
async def test_a_sweep_crashing_for_good_reports_the_whole_sweep(monkeypatch):
    """Given un repaso que revienta siempre / When todo el día / Then 3 intentos y aviso (None)."""
    from datetime import timedelta

    avisos: list[int | None] = []

    async def borra():
        raise RuntimeError("se cayó la base")

    monkeypatch.setattr(modulo, "con_candado", _con_candado_falso())
    monkeypatch.setattr(modulo, "ReintentaLasRevocaciones", lambda *a, **k: _Servicio([]))
    tarea, reloj = _tarea_con_reloj(borra, avisos)

    for _ in range(120):
        await tarea.vuelta()
        reloj["ahora"] += timedelta(minutes=1)

    assert avisos == [None]


@pytest.mark.asyncio
async def test_a_failing_notice_is_retried_alone_and_given_once(monkeypatch):
    """
    Given: Una cuenta pendiente que falla siempre, y el aviso a Sentry que falla dos veces
    When: Vueltas cada minuto todo el día
    Then: La vuelta nunca se rompe; el repaso, solo 3 veces; el aviso se reintenta solo él
          en las vueltas siguientes hasta que sale, una vez, y no más ese día
    """
    from datetime import timedelta

    repasos: list[int] = []
    intentos_del_aviso: list[int | None] = []

    async def borra():
        repasos.append(1)
        return RepasoDeLasPendientes(fallidas=2)

    def aviso(n):
        intentos_del_aviso.append(n)
        if len(intentos_del_aviso) <= 2:
            raise RuntimeError("sentry")

    monkeypatch.setattr(modulo, "con_candado", _con_candado_falso())
    monkeypatch.setattr(modulo, "ReintentaLasRevocaciones", lambda *a, **k: _Servicio([]))
    tarea, reloj = _tarea_con_reloj(borra)
    tarea._avisa_de_pendientes = aviso

    for _ in range(120):
        resumen = await tarea.vuelta()
        reloj["ahora"] += timedelta(minutes=1)

    assert resumen.revocadas == 1
    assert len(repasos) == 3
    assert intentos_del_aviso == [2, 2, 2]


def test_the_sentry_notice_of_failed_deletions_carries_only_a_count(monkeypatch):
    """Given el aviso de los borrados fallidos / When sale / Then solo un número, en warning."""
    mensajes: list[tuple] = []
    monkeypatch.setattr(
        modulo.sentry_sdk, "capture_message", lambda m, level: mensajes.append((m, level))
    )

    modulo.avisa_de_los_borrados_fallidos(4)
    modulo.avisa_de_los_borrados_fallidos(None)

    assert mensajes == [
        ("Pending Apple deletions still failing after 3 tries today: 4 accounts", "warning"),
        ("Pending Apple deletions still failing after 3 tries today: the whole sweep", "warning"),
    ]


@pytest.mark.asyncio
async def test_a_pending_account_that_failed_is_retried_after_the_wait(monkeypatch):
    """
    Given: Un repaso en que una cuenta falla, y el siguiente sin fallos
    When: Vueltas cada minuto
    Then: Se repite a los 5 minutos, y hecho ya no más ese día; sin aviso
    """
    from datetime import timedelta

    resultados = [RepasoDeLasPendientes(borradas=2, fallidas=1), RepasoDeLasPendientes()]
    repasos: list[int] = []
    avisos: list[int | None] = []

    async def borra():
        repasos.append(1)
        return resultados[len(repasos) - 1]

    monkeypatch.setattr(modulo, "con_candado", _con_candado_falso())
    monkeypatch.setattr(modulo, "ReintentaLasRevocaciones", lambda *a, **k: _Servicio([]))
    tarea, reloj = _tarea_con_reloj(borra, avisos)

    for _ in range(60):
        await tarea.vuelta()
        reloj["ahora"] += timedelta(minutes=1)

    assert len(repasos) == 2 and avisos == []


@pytest.mark.asyncio
async def test_a_notice_that_never_went_out_is_dropped_the_next_day(monkeypatch):
    """
    Given: Un día en que el repaso se agota y el aviso a Sentry no sale nunca; al día
           siguiente el repaso va bien
    When: Vueltas de los dos días
    Then: El segundo día no sale el aviso del primero (es de otro día; si hoy volviera a
          agotarse, saldría el de hoy)
    """
    from datetime import timedelta

    dia = {"n": 1}
    del_dia_2: list[int | None] = []

    async def borra():
        return RepasoDeLasPendientes(fallidas=1 if dia["n"] == 1 else 0)

    def aviso(n):
        if dia["n"] == 1:
            raise RuntimeError("sentry")
        del_dia_2.append(n)

    monkeypatch.setattr(modulo, "con_candado", _con_candado_falso())
    monkeypatch.setattr(modulo, "ReintentaLasRevocaciones", lambda *a, **k: _Servicio([]))
    tarea, reloj = _tarea_con_reloj(borra)
    tarea._avisa_de_pendientes = aviso

    for _ in range(60):
        await tarea.vuelta()
        reloj["ahora"] += timedelta(minutes=1)
    dia["n"] = 2
    reloj["ahora"] += timedelta(days=1)
    for _ in range(10):
        await tarea.vuelta()
        reloj["ahora"] += timedelta(minutes=1)

    assert del_dia_2 == []
