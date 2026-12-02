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


def test_log_link_with_google_writes_google_event(compartido):
    """
    Given: Google como proveedor
    When: Se apunta un vínculo
    Then: El evento de Google de siempre, con los mismos datos
    """
    modulo.SecurityAuditLogger().log_oauth_account_linked(
        provider=OAuthProvider.GOOGLE, user_id="u", automatic=True, ip_address="i", user_agent="a"
    )

    compartido.log_google_account_linked.assert_called_once_with(
        user_id="u", automatic=True, ip_address="i", user_agent="a"
    )


def test_log_unlink_with_google_writes_google_event(compartido):
    """
    Given: Google como proveedor
    When: Se apunta un desvínculo
    Then: El evento de Google de siempre, con su vía
    """
    modulo.SecurityAuditLogger().log_oauth_account_unlinked(
        provider=OAuthProvider.GOOGLE, user_id="u", ip_address="i", user_agent="a", via="profile"
    )

    compartido.log_google_account_unlinked.assert_called_once_with(
        user_id="u", ip_address="i", user_agent="a", via="profile"
    )


def test_log_with_unknown_provider_raises(compartido):
    """
    Given: Un proveedor sin evento propio
    When: Se apunta un vínculo o un desvínculo
    Then: Falla, y no escribe el evento de Google
    """
    with pytest.raises(NotImplementedError):
        modulo.SecurityAuditLogger().log_oauth_account_linked(
            provider=OTRO, user_id="u", automatic=False
        )
    with pytest.raises(NotImplementedError):
        modulo.SecurityAuditLogger().log_oauth_account_unlinked(provider=OTRO, user_id="u")

    compartido.log_google_account_linked.assert_not_called()
    compartido.log_google_account_unlinked.assert_not_called()
