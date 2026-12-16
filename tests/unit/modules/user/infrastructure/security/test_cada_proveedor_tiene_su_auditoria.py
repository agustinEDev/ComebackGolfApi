"""
Cada proveedor del enum tiene sus eventos de auditoría (revisión de la PR #119): antes
un proveedor que no fuera Google lanzaba NotImplementedError, que `registra_sin_romper`
se tragaba, y el vínculo no dejaba rastro. Y Apple escribe APPLE LINKED / APPLE UNLINKED.
"""

import json
from unittest.mock import MagicMock

import pytest

from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.security import security_audit_logger as modulo
from src.shared.domain.events.security_events import (
    AppleAccountLinkedAuditEvent,
    AppleAccountUnlinkedAuditEvent,
    SecuritySeverity,
    UnverifiedAccountClaimedAuditEvent,
)


@pytest.mark.parametrize("proveedor", list(OAuthProvider))
def test_every_provider_logs_link_and_unlink_without_raising(monkeypatch, proveedor):
    """
    Given: Cada miembro de OAuthProvider
    When: Se apunta un vínculo y un desvínculo
    Then: Ninguno lanza, y cada uno escribe el evento de SU proveedor
    """
    compartido = MagicMock()
    monkeypatch.setattr(modulo, "get_security_logger", lambda: compartido)
    auditoria = modulo.SecurityAuditLogger()

    auditoria.log_oauth_account_linked(provider=proveedor, user_id="u", automatic=True)
    auditoria.log_oauth_account_unlinked(provider=proveedor, user_id="u", via="password_reset")

    getattr(compartido, f"log_{proveedor.value}_account_linked").assert_called_once_with(
        user_id="u", automatic=True, ip_address="unknown", user_agent="unknown"
    )
    getattr(compartido, f"log_{proveedor.value}_account_unlinked").assert_called_once_with(
        user_id="u", ip_address="unknown", user_agent="unknown", via="password_reset"
    )
    otros = [p for p in OAuthProvider if p != proveedor]
    for otro in otros:
        getattr(compartido, f"log_{otro.value}_account_linked").assert_not_called()
        getattr(compartido, f"log_{otro.value}_account_unlinked").assert_not_called()


@pytest.mark.parametrize(
    ("evento", "linea"),
    [
        (
            AppleAccountLinkedAuditEvent(
                user_id="u-1", ip_address="203.0.113.1", user_agent="Safari", automatic=True
            ),
            "APPLE LINKED | User u-1 | automatically, by email",
        ),
        (
            AppleAccountUnlinkedAuditEvent(
                user_id="u-1", ip_address="203.0.113.1", user_agent="Safari", via="profile"
            ),
            "APPLE UNLINKED | User u-1 | by the user",
        ),
    ],
)
def test_apple_events_with_user_write_apple_line_and_severity(evento, linea):
    """
    Given: Los eventos de Apple
    When: Se pide su línea
    Then: Dicen APPLE; quitar es HIGH (quita una forma de entrar), vincular MEDIUM (lo
          normal: al log, no a Sentry)
    """
    assert evento.resumen("User u-1") == linea
    esperada = (
        SecuritySeverity.MEDIUM
        if isinstance(evento, AppleAccountLinkedAuditEvent)
        else SecuritySeverity.HIGH
    )
    assert evento.severity == esperada
    assert json.dumps(evento.to_dict())


def test_apple_unlinked_with_unknown_via_is_refused():
    """
    Given: Un via que no es ni el perfil ni el restablecimiento
    When: Se construye el evento de Apple
    Then: ValueError
    """
    with pytest.raises(ValueError, match="via"):
        AppleAccountUnlinkedAuditEvent(user_id="u", ip_address="i", user_agent="a", via="reset")


def test_claim_event_without_via_is_refused():
    """
    Given: Una toma sin `via` (antes valía «google» por defecto)
    When: Se construye
    Then: ValueError: no se atribuye a Google lo que hizo otro
    """
    with pytest.raises(ValueError, match="via"):
        UnverifiedAccountClaimedAuditEvent(user_id="u", ip_address="i", user_agent="a")


def test_claim_event_with_apple_writes_links_removed():
    """
    Given: Una toma por Apple que quitó dos vínculos
    When: Se pide su línea y su diccionario
    Then: VIA APPLE y `links_removed`, sin `google_unlinked`
    """
    evento = UnverifiedAccountClaimedAuditEvent(
        user_id="u", ip_address="i", user_agent="a", via="apple", links_removed=2
    )

    assert "UNVERIFIED ACCOUNT CLAIMED VIA APPLE" in evento.resumen("User u")
    assert "earlier links removed: 2" in evento.resumen("User u")
    datos = evento.to_dict()
    assert datos["links_removed"] == 2
    assert "google_unlinked" not in datos


def test_security_logger_apple_helpers_write_apple_events(monkeypatch):
    """
    Given: El SecurityLogger compartido
    When: Se apunta un Apple vinculado y uno desvinculado
    Then: Van los eventos de Apple, con sus datos
    """
    from src.shared.infrastructure.logging.security_logger import SecurityLogger

    apuntados = []
    monkeypatch.setattr(SecurityLogger, "log_security_event", lambda self, e: apuntados.append(e))
    compartido = SecurityLogger.__new__(SecurityLogger)

    compartido.log_apple_account_linked(
        user_id="u", automatic=False, ip_address="i", user_agent="a"
    )
    compartido.log_apple_account_unlinked(
        user_id="u", ip_address="i", user_agent="a", via="profile"
    )

    assert [type(e) for e in apuntados] == [
        AppleAccountLinkedAuditEvent,
        AppleAccountUnlinkedAuditEvent,
    ]
    assert apuntados[0].automatic is False
    assert apuntados[1].via == "profile"
