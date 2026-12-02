"""
Cada proveedor del enum tiene su aviso por correo al vincularlo o desvincularlo (BE #753,
revisión de la PR #119): un proveedor nuevo sin él solo quedaría en el log, sin que el
dueño del buzón se enterase.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.services import cierra_lo_que_no_se_probo as modulo
from src.modules.user.application.services.cierra_lo_que_no_se_probo import avisa_del_vinculo
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider


def _cuenta(verificada: bool = True) -> User:
    return User.create_from_oauth(
        first_name="Ana",
        last_name="Dueña",
        email_str="ana@example.com",
        email_verified=verificada,
    )


def test_every_provider_has_a_link_notice():
    """
    Given: Todos los miembros de OAuthProvider
    When: Se mira la tabla de avisos
    Then: Todos tienen el suyo
    """
    assert set(modulo._AVISOS_DEL_VINCULO) == set(OAuthProvider)


@pytest.mark.asyncio
@pytest.mark.parametrize("vinculado", [True, False])
async def test_avisa_del_vinculo_with_apple_sends_the_apple_notice(vinculado):
    """
    Given: Una cuenta verificada
    When: Se avisa de un Apple vinculado o desvinculado
    Then: Sale el correo de Apple (no el de Google), con su correo y su nombre
    """
    correos = MagicMock()
    correos.send_apple_account_notice = AsyncMock(return_value=True)
    correos.send_google_account_notice = AsyncMock(return_value=True)
    cuenta = _cuenta()

    await avisa_del_vinculo(correos, cuenta, OAuthProvider.APPLE, linked=vinculado)

    correos.send_apple_account_notice.assert_awaited_once_with(
        to_email="ana@example.com", user_name="Ana", linked=vinculado
    )
    correos.send_google_account_notice.assert_not_awaited()


@pytest.mark.asyncio
async def test_avisa_del_vinculo_with_apple_and_unverified_email_sends_nothing():
    """
    Given: Una cuenta con el correo sin verificar
    When: Se avisa de un Apple vinculado
    Then: No sale nada (como con Google: solo a un correo verificado)
    """
    correos = MagicMock()
    correos.send_apple_account_notice = AsyncMock(return_value=True)

    await avisa_del_vinculo(correos, _cuenta(verificada=False), OAuthProvider.APPLE, linked=True)

    correos.send_apple_account_notice.assert_not_awaited()


@pytest.mark.asyncio
async def test_avisa_del_vinculo_with_apple_failing_does_not_raise():
    """
    Given: El correo de Apple falla
    When: Se avisa
    Then: No lanza: la operación ya está hecha
    """
    correos = MagicMock()
    correos.send_apple_account_notice = AsyncMock(side_effect=RuntimeError("smtp"))

    await avisa_del_vinculo(correos, _cuenta(), OAuthProvider.APPLE, linked=True)
