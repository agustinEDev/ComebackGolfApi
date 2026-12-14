"""
Borrar una cuenta con Apple (ADR-060): el token se encola en la transacción del borrado y,
ya confirmado, se intenta revocar al momento (decisión del diseño: revocar tras el
commit). Revocado, sale de la cola; si Apple falla, el borrado vale igual y queda en ella.
"""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
)
from src.modules.user.application.services.anonimiza_la_cuenta import AnonimizaLaCuenta
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.use_cases.admin_delete_user_use_case import (
    AdminDeleteUserUseCase,
)
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from tests.unit.modules.user.apple_de_prueba import SERVICES_ID, AppleFalso, cifrado, cuenta

pytestmark = pytest.mark.asyncio


class _AppleQueMiraElCommit(AppleFalso):
    """Apunta, en cada revocación, si la transacción del borrado ya se confirmó."""

    def __init__(self, uow, **kwargs):
        super().__init__(**kwargs)
        self._uow_del_borrado = uow
        self.confirmado_al_revocar: list[bool] = []

    async def revoca(self, refresh_token, client_id):
        self.confirmado_al_revocar.append(self._uow_del_borrado.committed)
        await super().revoca(refresh_token, client_id)


class _BorraLosVinculos:
    """El borrador de datos personales que quita sus vínculos, como el de verdad."""

    def __init__(self, uow):
        self._uow = uow

    async def borra_los_de(self, user_id):
        vinculos = await self._uow.oauth_accounts.find_by_user_id(user_id)
        for vinculo in vinculos:
            await self._uow.oauth_accounts.delete(vinculo)
        return {"user_oauth_accounts": len(vinculos)}


class _NadaLaRetiene:
    async def lo_que_la_retiene(self, user_id):
        return []

    async def retira_sus_solicitudes(self, user_id):
        return 0


async def _con_apple(uow):
    user = cuenta()
    async with uow:
        await uow.users.save(user)
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(
                user.id,
                OAuthProvider.APPLE,
                "apple-sub-1",
                "ana@example.com",
                refresh_token_cifrado=cifrado().cifra(
                    "rt-1", contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE
                ),
                client_id=SERVICES_ID,
                is_private_email=False,
            )
        )
    return user


def _borrado(uow, apple, *, propia=None, purga=None) -> AdminDeleteUserUseCase:
    # La propia de la revocación, por defecto sobre el mismo almacén: la misma base de datos
    return AdminDeleteUserUseCase(
        uow,
        AnonimizaLaCuenta(_NadaLaRetiene(), [_BorraLosVinculos(uow)]),
        security_audit=MagicMock(),
        quick_match_purge=purga or AsyncMock(),
        revocaciones=IntentaLasRevocaciones(propia or uow, apple, cifrado()),
        reloj=lambda: datetime(2026, 12, 3),
    )


def _rota() -> MagicMock:
    """Una unidad de trabajo cuya base de datos falla al entrar."""
    rota = MagicMock()
    rota.__aenter__ = AsyncMock(side_effect=RuntimeError("db down"))
    rota.__aexit__ = AsyncMock(return_value=False)
    return rota


async def _cola(uow):
    async with uow:
        return uow.apple_revocations.todas()


async def test_delete_account_with_apple_revokes_after_commit_and_dequeues():
    """
    Given: Una cuenta con Apple (con token) que nada retiene
    When: El administrador la borra
    Then: Apple revoca ese token con el borrado ya confirmado, y la cola queda vacía
    """
    uow = InMemoryUnitOfWork()
    apple = _AppleQueMiraElCommit(uow)
    user = await _con_apple(uow)

    await _borrado(uow, apple).execute(str(user.id), actor_user_id="admin")

    assert apple.revocados == [("rt-1", SERVICES_ID)]
    assert apple.confirmado_al_revocar == [True]
    assert await _cola(uow) == []


async def test_delete_account_when_the_commit_fails_raises_and_revokes_nothing():
    """
    Given: Una cuenta con Apple y el commit del borrado que falla
    When: El administrador la borra
    Then: El error sube y Apple no se llama (nada se borró)
    """
    uow = InMemoryUnitOfWork()
    apple = _AppleQueMiraElCommit(uow)
    user = await _con_apple(uow)
    uow.commit = AsyncMock(side_effect=RuntimeError("commit failed"))

    with pytest.raises(RuntimeError, match="commit failed"):
        await _borrado(uow, apple).execute(str(user.id), actor_user_id="admin")

    assert apple.revocados == []


async def test_delete_account_when_apple_fails_keeps_it_queued():
    """
    Given: Una cuenta con Apple y Apple que no revoca
    When: Se borra
    Then: Borrada igual (anonimizada) y la revocación sigue en la cola
    """
    uow = InMemoryUnitOfWork()
    user = await _con_apple(uow)

    await _borrado(uow, AppleFalso(falla_la_revocacion=True)).execute(
        str(user.id), actor_user_id="admin"
    )

    async with uow:
        borrada = await uow.users.find_by_id(user.id)
    assert borrada.is_anonymized
    assert len(await _cola(uow)) == 1


async def test_admin_delete_when_revocation_db_fails_still_deletes_and_purges():
    """
    Given: La base de datos de la revocación rota y Apple que no revoca
    When: El administrador borra la cuenta
    Then: Borrada, con la purga hecha, y la revocación sigue en la cola
    """
    uow, purga = InMemoryUnitOfWork(), AsyncMock()
    user = await _con_apple(uow)

    await _borrado(uow, AppleFalso(falla_la_revocacion=True), propia=_rota(), purga=purga).execute(
        str(user.id), actor_user_id="admin"
    )

    async with uow:
        assert (await uow.users.find_by_id(user.id)).is_anonymized
    purga.execute.assert_awaited_once()
    assert len(await _cola(uow)) == 1


async def test_admin_delete_revokes_after_the_purge():
    """
    Given: Una cuenta con Apple
    When: Se borra
    Then: La purga va antes que la revocación (es lo último)
    """
    uow, orden, apple = InMemoryUnitOfWork(), [], AppleFalso()
    user = await _con_apple(uow)
    purga = AsyncMock()
    purga.execute.side_effect = lambda *_: orden.append("purga") or 0
    revoca = apple.revoca

    async def _revoca(token, client_id):
        orden.append("revoca")
        await revoca(token, client_id)

    apple.revoca = _revoca

    await _borrado(uow, apple, purga=purga).execute(str(user.id), actor_user_id="admin")

    assert orden == ["purga", "revoca"]


async def test_own_delete_when_revocation_db_fails_still_deletes_and_emails():
    """
    Given: Su dueño borra una cuenta con Apple, con la base de datos de la revocación rota
    When: Confirma con su contraseña
    Then: deleted, el correo de cuenta eliminada sale, y lo último es la revocación
    """
    from src.modules.user.application.dto.account_deletion_dto import (
        DeleteOwnAccountRequestDTO,
    )
    from src.modules.user.application.use_cases.delete_own_account_use_case import (
        DeleteOwnAccountUseCase,
    )

    uow, orden = InMemoryUnitOfWork(), []
    user = await _con_apple(uow)
    correo = AsyncMock()
    correo.send_account_deleted_notice.side_effect = lambda *_: orden.append("correo") or True
    buzon = AsyncMock()
    buzon.send.side_effect = lambda **_: orden.append("buzon") or True
    propia = _rota()

    def _apunta_y_falla(*_):
        orden.append("revocacion")
        raise RuntimeError("db down")

    propia.__aenter__.side_effect = _apunta_y_falla
    apple = AppleFalso(falla_la_revocacion=True)
    caso = DeleteOwnAccountUseCase(
        uow,
        AnonimizaLaCuenta(_NadaLaRetiene(), [_BorraLosVinculos(uow)]),
        email_service=correo,
        buzon=buzon,
        security_audit=MagicMock(),
        quick_match_purge=AsyncMock(),
        revocaciones=IntentaLasRevocaciones(propia, apple, cifrado()),
    )

    respuesta = await caso.execute(
        DeleteOwnAccountRequestDTO(user_id=str(user.id.value), password="SecureP@ssw0rd123!")
    )

    assert respuesta.result == "deleted"
    assert orden == ["correo", "buzon", "revocacion"]


async def test_apple_only_account_deletes_with_the_emailed_code_and_revokes():
    """
    Given: Una cuenta solo de Apple (sin contraseña ni otro proveedor, ADR-061 decisión 2)
    When: Pide el código de borrado y confirma con él
    Then: deleted; el correo lleva el código; Apple revoca su token tras el borrado y la
          cola queda vacía
    """
    from src.modules.user.application.dto.account_deletion_dto import (
        DeleteOwnAccountRequestDTO,
        RequestDeletionCodeRequestDTO,
    )
    from src.modules.user.application.use_cases.delete_own_account_use_case import (
        DeleteOwnAccountUseCase,
    )
    from src.modules.user.application.use_cases.request_account_deletion_code_use_case import (
        RequestAccountDeletionCodeUseCase,
    )

    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    async with uow:
        await uow.users.save(user)
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(
                user.id,
                OAuthProvider.APPLE,
                "apple-sub-1",
                "abc@privaterelay.appleid.com",
                refresh_token_cifrado=cifrado().cifra(
                    "rt-1", contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE
                ),
                client_id=SERVICES_ID,
                is_private_email=True,
            )
        )
    correo = AsyncMock()
    correo.send_account_deletion_code.return_value = True
    await RequestAccountDeletionCodeUseCase(uow, correo).execute(
        RequestDeletionCodeRequestDTO(user_id=str(user.id))
    )
    (_, _, codigo) = correo.send_account_deletion_code.call_args.args
    apple = _AppleQueMiraElCommit(uow)

    respuesta = await DeleteOwnAccountUseCase(
        uow,
        AnonimizaLaCuenta(_NadaLaRetiene(), [_BorraLosVinculos(uow)]),
        email_service=correo,
        buzon=AsyncMock(),
        security_audit=MagicMock(),
        quick_match_purge=AsyncMock(),
        revocaciones=IntentaLasRevocaciones(uow, apple, cifrado()),
    ).execute(DeleteOwnAccountRequestDTO(user_id=str(user.id), code=codigo))

    assert respuesta.result == "deleted"
    assert apple.revocados == [("rt-1", SERVICES_ID)]
    assert apple.confirmado_al_revocar == [True]
    assert await _cola(uow) == []
