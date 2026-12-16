"""
Vincular Google o Apple a una cuenta es lo normal: queda en el registro de auditoría, pero
no va a Sentry (MEDIUM; antes HIGH, y cada vinculación saltaba como «Security event:
GoogleAccountLinkedAuditEvent»).

| Caso | Situación                                     | Resultado                               |
|------|-----------------------------------------------|-----------------------------------------|
| V1   | Se vincula un Google o un Apple (a mano o     | MEDIUM; su línea en el log; nada a      |
|      | automático por correo)                        | Sentry                                  |
| V2   | Se desvincula                                 | Sigue HIGH y va a Sentry                |
"""

import json
import shutil
import tempfile
from pathlib import Path

import pytest

from src.shared.domain.events.security_events import (
    AppleAccountLinkedAuditEvent,
    GoogleAccountLinkedAuditEvent,
    GoogleAccountUnlinkedAuditEvent,
    SecuritySeverity,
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


@pytest.mark.parametrize("proveedor", ["google", "apple"])
@pytest.mark.parametrize("automatico", [False, True])
def test_log_account_linked_writes_log_without_sentry(a_sentry, proveedor, automatico):
    """
    V1. Given el log de seguridad
    When: se vincula un Google o un Apple (a mano o automático por correo)
    Then: MEDIUM, su línea queda en el log, y nada va a Sentry
    """
    carpeta = Path(tempfile.mkdtemp())
    try:
        registro = SecurityLogger(log_dir=carpeta, log_file="vincular.log")
        getattr(registro, f"log_{proveedor}_account_linked")(
            user_id="u-1", automatic=automatico, ip_address=IP, user_agent=UA
        )
        registro.vacia()
        contenido = (carpeta / "vincular.log").read_text()
    finally:
        shutil.rmtree(carpeta)

    assert f"{proveedor.upper()} LINKED | User u-1" in contenido
    entrada = json.loads(contenido.strip().split("\n")[-1])
    assert entrada["extra"]["severity"] == "MEDIUM"
    assert a_sentry == []


def test_account_events_linked_medium_unlinked_high_to_sentry(a_sentry):
    """
    V1-V2. Given los eventos de vincular (Google, Apple) y de desvincular
    When: se mandan a Sentry
    Then: vincular es MEDIUM y no va; desvincular sigue HIGH y va
    """
    vinculados = [
        cls(user_id="u-1", ip_address=IP, user_agent=UA)
        for cls in (GoogleAccountLinkedAuditEvent, AppleAccountLinkedAuditEvent)
    ]
    quitado = GoogleAccountUnlinkedAuditEvent(user_id="u-1", ip_address=IP, user_agent=UA)

    for evento in [*vinculados, quitado]:
        modulo.avisa_a_sentry(evento)

    assert {e.severity for e in vinculados} == {SecuritySeverity.MEDIUM}
    assert quitado.severity is SecuritySeverity.HIGH
    assert a_sentry == ["Security event: GoogleAccountUnlinkedAuditEvent"]
