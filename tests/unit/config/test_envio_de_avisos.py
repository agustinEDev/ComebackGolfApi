"""
La tarea del envío de los avisos al móvil (ADR-063, caso 8 de la tabla del 4 dic 2026):
cada 10 segundos, con su propio candado de Postgres solo para reclamar (y purgar una vez
por hora), y el envío fuera del candado. Una vuelta que revienta no para las siguientes.
Solo con APNs o FCM y fuera de los tests; se arranca en el lifespan.
"""

from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from src.config import envio_de_avisos as modulo
from src.config.cierre_de_inscripciones import CANDADO_DEL_CIERRE_DE_INSCRIPCIONES
from src.config.cierre_de_partidas_rapidas import CANDADO_DEL_CIERRE
from src.config.configuracion_de_push import ConfiguracionDePush
from src.config.envio_de_avisos import (
    CANDADO_DEL_ENVIO_DE_AVISOS,
    INTERVALO_SEGUNDOS,
    EnvioDeAvisos,
    envio_activado,
    sender_de,
)
from src.config.limpieza_de_sesiones import CANDADO_DE_LA_LIMPIEZA
from src.config.refresco_de_handicaps import CANDADO_DEL_VIGILANTE
from src.config.reintento_de_revocaciones import CANDADO_DEL_REINTENTO
from src.modules.user.application.services.envia_los_avisos import ResumenDelEnvio
from src.modules.user.domain.value_objects.push_token import PushPlatform

RAIZ = Path(__file__).resolve().parents[3]
AHORA = datetime(2026, 12, 4, 12, 0)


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

    def __call__(self):
        return _Sesion()


class _Sesion:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class _Sender:
    def __init__(self):
        self.cerrado = False

    async def cierra(self):
        self.cerrado = True


class _Servicio:
    """El servicio del envío, simulado: apunta qué hace y si tenía el candado."""

    def __init__(self, registro, estado, avisos):
        self.registro, self.estado, self.avisos = registro, estado, avisos

    async def purga(self):
        self.registro.append(("purga", self.estado["candado"]))
        return 0

    async def reclama(self):
        self.registro.append(("reclama", self.estado["candado"]))
        return uuid4(), self.avisos

    async def procesa(self, lease_id, avisos):
        self.registro.append(("procesa", self.estado["candado"]))
        return ResumenDelEnvio(alertas=1)


def _tarea(monkeypatch, avisos=("aviso",), reloj=None):
    registro, estado = [], {"candado": False}

    async def con_candado(motor, clave, trabajo):
        assert clave == CANDADO_DEL_ENVIO_DE_AVISOS
        estado["candado"] = True
        try:
            return await trabajo()
        finally:
            estado["candado"] = False

    monkeypatch.setattr(modulo, "con_candado", con_candado)
    # La sesión falsa no tiene eventos: el tope se prueba contra la base de datos
    monkeypatch.setattr(modulo, "con_tope", lambda sesion, _ms: sesion)
    tarea = EnvioDeAvisos(_Fabrica(), _Sender(), reloj=reloj or (lambda: AHORA))
    monkeypatch.setattr(
        tarea, "_servicio", lambda sesion: _Servicio(registro, estado, list(avisos))
    )
    return tarea, registro


@pytest.mark.asyncio
async def test_vuelta_claims_under_the_lock_and_sends_outside_it(monkeypatch):
    """
    Given: Avisos que tocan
    When: Pasa una vuelta
    Then: Purga y reclama con el candado; envía ya sin él
    """
    tarea, registro = _tarea(monkeypatch)

    resumen = await tarea.vuelta()

    assert registro == [("purga", True), ("reclama", True), ("procesa", False)]
    assert resumen.alertas == 1


@pytest.mark.asyncio
async def test_vuelta_purges_once_an_hour(monkeypatch):
    """
    Given: Una vuelta ya purgó
    When: Pasan otra a los 10 s y otra a la hora
    Then: Solo la primera y la de la hora purgan
    """
    reloj = {"ahora": AHORA}
    tarea, registro = _tarea(monkeypatch, avisos=(), reloj=lambda: reloj["ahora"])

    await tarea.vuelta()
    reloj["ahora"] = AHORA + timedelta(seconds=10)
    await tarea.vuelta()
    reloj["ahora"] = AHORA + timedelta(hours=1)
    await tarea.vuelta()

    assert [r for r, _ in registro].count("purga") == 2


@pytest.mark.asyncio
async def test_vuelta_with_nothing_due_sends_nothing(monkeypatch):
    """
    Given: Nada que toque
    When: Pasa una vuelta
    Then: No se procesa nada
    """
    tarea, registro = _tarea(monkeypatch, avisos=())

    assert await tarea.vuelta() == ResumenDelEnvio()
    assert ("procesa", False) not in registro


@pytest.mark.asyncio
async def test_vuelta_with_the_lock_taken_is_skipped(monkeypatch):
    """
    Given: Otro proceso con el candado
    When: Pasa una vuelta
    Then: None
    """

    async def con_candado(motor, clave, trabajo):
        return None

    monkeypatch.setattr(modulo, "con_candado", con_candado)

    assert await EnvioDeAvisos(_Fabrica(), _Sender()).vuelta() is None


@pytest.mark.asyncio
async def test_vigilar_every_ten_seconds_survives_a_failing_round_and_closes_on_exit(
    monkeypatch,
):
    """
    Given: Una primera vuelta que revienta
    When: La tarea vigila
    Then: Espera 10 s, hace la segunda igual y, al salir, cierra las conexiones
    """
    vueltas: list[int] = []

    async def vuelta(self):
        vueltas.append(1)
        if len(vueltas) == 1:
            raise RuntimeError("se cayó la base")

    monkeypatch.setattr(EnvioDeAvisos, "vuelta", vuelta)
    esperas = _Esperas(vueltas=2)
    sender = _Sender()

    with pytest.raises(_FinError):
        await EnvioDeAvisos(_Fabrica(), sender, esperar=esperas).vigilar()

    assert len(vueltas) == 2
    assert esperas.esperas == [INTERVALO_SEGUNDOS, INTERVALO_SEGUNDOS]
    assert INTERVALO_SEGUNDOS == 10
    assert sender.cerrado


def test_its_lock_is_its_own():
    """Given los candados de las tareas / Then el del envío es otro."""
    otros = {
        CANDADO_DEL_CIERRE,
        CANDADO_DE_LA_LIMPIEZA,
        CANDADO_DEL_REINTENTO,
        CANDADO_DEL_CIERRE_DE_INSCRIPCIONES,
        CANDADO_DEL_VIGILANTE,
    }
    assert CANDADO_DEL_ENVIO_DE_AVISOS not in otros


@pytest.mark.parametrize(
    ("entorno", "push", "encendido"),
    [
        ({}, ConfiguracionDePush(apns=True), True),
        ({}, ConfiguracionDePush(fcm=True), True),
        ({}, ConfiguracionDePush(), False),
        ({"TESTING": "true"}, ConfiguracionDePush(apns=True), False),
    ],
)
def test_envio_activado_needs_a_provider_and_not_tests(entorno, push, encendido):
    """Given el entorno y los proveedores / Then solo con alguno y fuera de los tests."""
    assert envio_activado(entorno, push) is encendido


def test_sender_de_has_only_the_configured_providers():
    """Given solo FCM configurado / Then acepta Android y no iOS."""
    from tests.unit.modules.user.infrastructure.external.test_push_senders import CUENTA

    sender = sender_de(ConfiguracionDePush(fcm=True, fcm_service_account_json=CUENTA))

    assert sender.acepta(PushPlatform.ANDROID)
    assert not sender.acepta(PushPlatform.IOS)


def test_the_lifespan_starts_it_with_its_own_condition():
    """Given main.py / Then arranca el envío con su condición."""
    texto = (RAIZ / "main.py").read_text()

    assert "if envio_activado(os.environ, settings.PUSH):" in texto
    assert "EnvioDeAvisos(async_session_maker, sender_de(settings.PUSH)).vigilar()" in texto


@pytest.mark.parametrize(
    "campo", ["usuarios_fallidos", "caducados", "numeros_sin_cambio", "soltados", "alertas"]
)
def test_a_pass_with_only_failed_users_or_stale_rows_is_logged(campo):
    """Given una vuelta que solo tuvo eso / Then se cuenta en el log (solo cuentas)."""
    from src.config.envio_de_avisos import _hubo_algo

    assert _hubo_algo(ResumenDelEnvio(**{campo: 1}))
    assert not _hubo_algo(ResumenDelEnvio())
