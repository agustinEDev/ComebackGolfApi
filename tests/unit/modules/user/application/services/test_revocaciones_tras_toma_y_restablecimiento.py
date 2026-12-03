"""
Revisor M1 (PR 7a): restablecer la contraseña y la toma de una cuenta sin verificar quitan
los vínculos y encolan sus tokens de Apple; ahora, además, los intentan revocar como
último paso, en su propia sesión, sin cambiar la respuesta.

  Caso                                       | Resultado
  -------------------------------------------|------------------------------------------
  restablecer, cuenta verificada con Apple   | restablecida; Apple revoca sus dos tokens
                                             |   (web y app), la cola vacía
  restablecer, cuenta sin verificar con Apple| igual (la toma)
  restablecer con la BD de la revocación rota| restablecida igual; los tokens en la cola
  toma por Google de una cuenta con Apple    | entra con Google; Apple revoca el token
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.config.rechazos_del_enlace_de_recuperacion import RechazosDelEnlaceEnMemoria
from src.modules.user.application.dto.user_dto import ResetPasswordRequestDTO
from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
)
from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.resuelve_la_cuenta_externa import (
    ResuelveLaCuentaExterna,
)
from src.modules.user.application.use_cases.reset_password_use_case import (
    ResetPasswordUseCase,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.infrastructure.security.security_audit_logger import SecurityAuditLogger
from tests.unit.modules.user.apple_de_prueba import BUNDLE_ID, SERVICES_ID, AppleFalso, cifrado

pytestmark = pytest.mark.asyncio

NUEVA = "OtraClave#2026segura"


def _cifrado(texto: str) -> str:
    return cifrado().cifra(texto, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)


async def _cuenta_con_apple(uow, *, verificada: bool) -> tuple[User, str]:
    cuenta = User.create(
        first_name="Ana",
        last_name="Lopez",
        email_str="ana@example.com",
        plain_password="Vieja#2026clave",
    )
    if verificada:
        cuenta.confirm_email_ownership()
    token = cuenta.generate_password_reset_token()
    vinculo = UserOAuthAccount.create(
        cuenta.id,
        OAuthProvider.APPLE,
        "apple-sub-1",
        "ana@example.com",
        refresh_token_cifrado=_cifrado("rt-web"),
        client_id=SERVICES_ID,
        is_private_email=False,
    )
    vinculo.actualiza_el_token(_cifrado("rt-app"), BUNDLE_ID)
    async with uow:
        await uow.users.save(cuenta)
        await uow.oauth_accounts.save(vinculo)
    return cuenta, token


async def _cola(uow):
    async with uow:
        return await uow.apple_revocations.find_pendientes(10)


def _restablecer(uow, apple, *, propia=None) -> ResetPasswordUseCase:
    return ResetPasswordUseCase(
        uow,
        AsyncMock(),
        security_audit=SecurityAuditLogger(),
        rechazos=RechazosDelEnlaceEnMemoria(),
        revocaciones=IntentaLasRevocaciones(propia or uow, apple, cifrado()),
    )


@pytest.mark.parametrize("verificada", [True, False], ids=["verificada", "toma"])
async def test_reset_with_apple_link_revokes_every_stored_token(verificada):
    """
    Given: Una cuenta con Apple y un token de cada cliente (web y app)
    When: Restablece la contraseña
    Then: Apple revoca los dos, cada uno con su client id, y la cola queda vacía
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    _, token = await _cuenta_con_apple(uow, verificada=verificada)

    await _restablecer(uow, apple).execute(ResetPasswordRequestDTO(token=token, new_password=NUEVA))

    assert sorted(apple.revocados) == sorted([("rt-app", BUNDLE_ID), ("rt-web", SERVICES_ID)])
    assert await _cola(uow) == []


async def test_reset_when_revocation_db_fails_still_resets_and_keeps_the_queue():
    """
    Given: La base de datos de la revocación rota
    When: Restablece la contraseña
    Then: Restablecida igual; los dos tokens siguen en la cola
    """
    uow = InMemoryUnitOfWork()
    rota = MagicMock()
    rota.__aenter__ = AsyncMock(side_effect=RuntimeError("db down"))
    cuenta, token = await _cuenta_con_apple(uow, verificada=True)

    await _restablecer(uow, AppleFalso(falla_la_revocacion=True), propia=rota).execute(
        ResetPasswordRequestDTO(token=token, new_password=NUEVA)
    )

    async with uow:
        assert (await uow.users.find_by_id(cuenta.id)).verify_password(NUEVA)
    assert len(await _cola(uow)) == 2


async def test_claim_by_google_revokes_the_removed_apple_token():
    """
    Given: Una cuenta SIN verificar con un Apple (con tokens)
    When: Entra un Google con ese correo verificado (la toma)
    Then: El Apple se quita y Apple revoca sus tokens; la cola, vacía
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    await _cuenta_con_apple(uow, verificada=False)
    resolutor = ResuelveLaCuentaExterna(
        uow,
        security_audit=MagicMock(),
        email_service=AsyncMock(),
        revocaciones=IntentaLasRevocaciones(uow, apple, cifrado()),
    )

    cuenta = await resolutor.resuelve(
        IdentidadExterna(
            provider=OAuthProvider.GOOGLE,
            subject="g-1",
            email="ana@example.com",
            email_verified=True,
            first_name="Ana",
            last_name="Lopez",
        ),
        ip_address="203.0.113.9",
        user_agent="UA",
    )

    assert cuenta.cerrado is not None
    assert len(apple.revocados) == 2
    assert await _cola(uow) == []
