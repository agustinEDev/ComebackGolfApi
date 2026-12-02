"""
El puerto apunta vínculos de cualquier proveedor; el adaptador, para Google, escribe el
mismo evento de siempre (GOOGLE LINKED / GOOGLE UNLINKED, con los mismos datos). Un
proveedor sin evento propio falla alto, no se apunta como si fuera Google.
"""

from unittest.mock import MagicMock

import pytest

from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.security import security_audit_logger as modulo
from tests.unit.modules.user.application.services._proveedor_de_prueba import OTRO


@pytest.fixture
def compartido(monkeypatch):
    """El SecurityLogger compartido, simulado."""
    log = MagicMock()
    monkeypatch.setattr(modulo, "get_security_logger", lambda: log)
    return log


def test_google_link_writes_the_google_event_as_before(compartido):
    """Given Google, When se apunta un vínculo, Then el evento de Google con sus datos."""
    modulo.SecurityAuditLogger().log_oauth_account_linked(
        provider=OAuthProvider.GOOGLE, user_id="u", automatic=True, ip_address="i", user_agent="a"
    )

    compartido.log_google_account_linked.assert_called_once_with(
        user_id="u", automatic=True, ip_address="i", user_agent="a"
    )


def test_google_unlink_writes_the_google_event_as_before(compartido):
    """Given Google, When se apunta un desvínculo, Then el evento de Google con su vía."""
    modulo.SecurityAuditLogger().log_oauth_account_unlinked(
        provider=OAuthProvider.GOOGLE, user_id="u", ip_address="i", user_agent="a", via="profile"
    )

    compartido.log_google_account_unlinked.assert_called_once_with(
        user_id="u", ip_address="i", user_agent="a", via="profile"
    )


def test_a_provider_without_its_event_is_not_logged_as_google(compartido):
    """Given otro proveedor, When se apunta, Then falla y no escribe el evento de Google."""
    with pytest.raises(NotImplementedError):
        modulo.SecurityAuditLogger().log_oauth_account_linked(
            provider=OTRO, user_id="u", automatic=False
        )
    with pytest.raises(NotImplementedError):
        modulo.SecurityAuditLogger().log_oauth_account_unlinked(provider=OTRO, user_id="u")

    compartido.log_google_account_linked.assert_not_called()
    compartido.log_google_account_unlinked.assert_not_called()
