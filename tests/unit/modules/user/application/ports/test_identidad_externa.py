"""La identidad externa no enseña sus datos sensibles en su repr (logs, trazas, Sentry)."""

from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider


def test_repr_with_email_and_refresh_token_hides_both():
    """
    Given: Una identidad con su correo y un refresh token del proveedor
    When: Se pinta con repr (lo que sale en un log o una traza)
    Then: Ni el correo ni el token aparecen; el proveedor y el nombre, sí
    """
    identidad = IdentidadExterna(
        provider=OAuthProvider.GOOGLE,
        subject="sub-1",
        email="ana@privaterelay.example",
        email_verified=True,
        first_name="Ana",
        last_name="Dueña",
        refresh_token="rt-secreto",
    )

    pintada = repr(identidad)

    assert "ana@privaterelay.example" not in pintada
    assert "rt-secreto" not in pintada
    assert "first_name='Ana'" in pintada
