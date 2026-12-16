"""
El vínculo nuevo de Google o Apple que hace el propio usuario es lo normal: queda en el
registro de auditoría (HIGH), pero no va a Sentry, donde saltaba como «Security event:
GoogleAccountLinkedAuditEvent». El automático por correo sí va, con su tope.

| Caso | Situación                                     | Resultado                               |
|------|-----------------------------------------------|-----------------------------------------|
| V1   | El usuario vincula un Google o un Apple       | HIGH, su línea («by the user») en el    |
|      |                                               | log; nada a Sentry                      |
| V2   | Se desvincula un Google o un Apple            | Va a Sentry                             |
| V3   | Vínculo automático por correo                 | Su línea («automatically, by email») en |
|      |                                               | el log, y va a Sentry                   |
"""

import json

import pytest

from src.shared.domain.events.security_events import (
    AppleAccountUnlinkedAuditEvent,
    GoogleAccountUnlinkedAuditEvent,
)
from src.shared.infrastructure.logging import security_logger as modulo
from src.shared.infrastructure.logging.security_logger import SecurityLogger

IP = "203.0.113.7"
UA = "Mozilla/5.0"


@pytest.fixture
def a_sentry(monkeypatch) -> list[str]:
    """Lo que se mandaría a Sentry, con el tope recién puesto."""
    llamadas: list[str] = []
    monkeypatch.setattr(modulo.sentry_sdk, "capture_message", lambda m, **k: llamadas.append(m))
    monkeypatch.setattr(modulo, "_TOPE", modulo.TopeDeSentry(reloj=lambda: 1000.0))
    return llamadas


@pytest.fixture
def registro(tmp_path):
    """Un log de seguridad propio en `tmp_path`, con su hilo parado al terminar."""
    log = SecurityLogger(log_dir=tmp_path, log_file="vincular.log")
    yield log
    log.para()


def _ultima_linea(registro, tmp_path) -> tuple[str, dict]:
    registro.vacia()
    contenido = (tmp_path / "vincular.log").read_text()
    return contenido, json.loads(contenido.strip().split("\n")[-1])


@pytest.mark.parametrize("proveedor", ["google", "apple"])
def test_log_manual_link_writes_high_line_without_sentry(a_sentry, registro, tmp_path, proveedor):
    """
    V1. Given el log de seguridad
    When: el usuario vincula un Google o un Apple (no automático)
    Then: su línea acaba en «by the user», HIGH, y nada va a Sentry
    """
    getattr(registro, f"log_{proveedor}_account_linked")(
        user_id="u-1", automatic=False, ip_address=IP, user_agent=UA
    )

    contenido, entrada = _ultima_linea(registro, tmp_path)
    assert f"{proveedor.upper()} LINKED | User u-1 | by the user" in contenido
    assert entrada["extra"]["severity"] == "HIGH"
    assert a_sentry == []


@pytest.mark.parametrize("proveedor", ["google", "apple"])
def test_log_automatic_link_writes_line_and_reaches_sentry(a_sentry, registro, tmp_path, proveedor):
    """
    V3. Given el log de seguridad
    When: se vincula un Google o un Apple automáticamente, por el correo
    Then: su línea acaba en «automatically, by email», y va a Sentry
    """
    getattr(registro, f"log_{proveedor}_account_linked")(
        user_id="u-1", automatic=True, ip_address=IP, user_agent=UA
    )

    contenido, entrada = _ultima_linea(registro, tmp_path)
    assert f"{proveedor.upper()} LINKED | User u-1 | automatically, by email" in contenido
    assert entrada["extra"]["severity"] == "HIGH"
    assert a_sentry == [f"Security event: {proveedor.capitalize()}AccountLinkedAuditEvent"]


@pytest.mark.parametrize(
    "evento", [GoogleAccountUnlinkedAuditEvent, AppleAccountUnlinkedAuditEvent]
)
def test_unlink_event_with_any_provider_reaches_sentry(a_sentry, evento):
    """
    V2. Given un Google o un Apple desvinculado
    When: se manda a Sentry
    Then: va
    """
    modulo.avisa_a_sentry(evento(user_id="u-1", ip_address=IP, user_agent=UA))

    assert a_sentry == [f"Security event: {evento.__name__}"]
