"""
Un vínculo con refresh token (Apple) que se quita sin pasar por el perfil se encola para
revocarlo, en la misma transacción (ADR-060): al tomar una cuenta sin verificar, al
restablecer la contraseña de una verificada y al borrar (anonimizar) la cuenta. Sin esto
el token quedaba vivo en Apple para siempre.
"""

from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from src.modules.user.application.services.anonimiza_la_cuenta import AnonimizaLaCuenta
from src.modules.user.application.services.cierra_lo_que_no_se_probo import (
    cierra_lo_que_no_se_probo,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)

pytestmark = pytest.mark.asyncio

TOKEN_CIFRADO = "k.token-cifrado"
SERVICES_ID = "com.comebackgolf.signin"


async def _cuenta(uow, *, con_apple=True, con_google=True, apple_sin_token=False) -> User:
    cuenta = User.create(
        first_name="Ana",
        last_name="Dueña",
        email_str="ana@example.com",
        plain_password="SecureP@ssw0rd123!",
    )
    async with uow:
        await uow.users.save(cuenta)
        if con_google:
            await uow.oauth_accounts.save(
                UserOAuthAccount.create(cuenta.id, OAuthProvider.GOOGLE, "g-1", "ana@example.com")
            )
        if con_apple:
            await uow.oauth_accounts.save(
                UserOAuthAccount.create(
                    cuenta.id,
                    OAuthProvider.APPLE,
                    "a-1",
                    "ana@example.com",
                    refresh_token_cifrado=None if apple_sin_token else TOKEN_CIFRADO,
                    client_id=None if apple_sin_token else SERVICES_ID,
                    is_private_email=False,
                )
            )
    return cuenta


async def _cola(uow) -> list[tuple[str, str]]:
    return [(r.token_cifrado, r.client_id) for r in uow.apple_revocations.todas()]


async def test_claim_with_apple_link_enqueues_its_revocation():
    """
    Given: Una cuenta sin verificar con un Apple (con token) y un Google que dejó otro
    When: Alguien demuestra el correo y se cierra lo que no se probó
    Then: Los dos vínculos se quitan, y el token de Apple queda en la cola, con su client id
    """
    uow = InMemoryUnitOfWork()
    cuenta = await _cuenta(uow)

    async with uow:
        cerrado = await cierra_lo_que_no_se_probo(uow, cuenta.id)

    assert set(cerrado.proveedores_quitados) == {OAuthProvider.GOOGLE, OAuthProvider.APPLE}
    assert await _cola(uow) == [(TOKEN_CIFRADO, SERVICES_ID)]


async def test_claim_with_apple_link_kept_by_salvo_enqueues_nothing():
    """
    Given: Una cuenta con un Apple, que es el mismo que demuestra el correo
    When: Se cierra lo que no se probó, salvo ese
    Then: Ese vínculo sigue y su token no se encola
    """
    uow = InMemoryUnitOfWork()
    cuenta = await _cuenta(uow)

    async with uow:
        await cierra_lo_que_no_se_probo(uow, cuenta.id, salvo=(OAuthProvider.APPLE, "a-1"))

    assert await _cola(uow) == []


async def test_claim_with_only_google_or_apple_without_token_enqueues_nothing():
    """
    Given: Una cuenta con Google y un Apple sin token guardado
    When: Se cierra lo que no se probó
    Then: Se quitan, y no se encola nada (no hay qué revocar)
    """
    uow = InMemoryUnitOfWork()
    cuenta = await _cuenta(uow, apple_sin_token=True)

    async with uow:
        await cierra_lo_que_no_se_probo(uow, cuenta.id)

    assert await _cola(uow) == []


class _NadaLaRetiene:
    async def lo_que_la_retiene(self, user_id):
        return []

    async def retira_sus_solicitudes(self, user_id):
        return 0


async def test_anonymize_with_apple_link_enqueues_before_deleting_personal_data():
    """
    Given: Una cuenta con un Apple con token, y un borrador que quita sus vínculos
    When: Se anonimiza
    Then: El token se encoló ANTES de que el borrador quitase el vínculo
    """
    uow = InMemoryUnitOfWork()
    cuenta = await _cuenta(uow, con_google=False)
    vista_por_el_borrador = []

    class _Borrador:
        async def borra_los_de(self, user_id):
            vista_por_el_borrador.extend(await _cola(uow))
            for vinculo in await uow.oauth_accounts.find_by_user_id(user_id):
                await uow.oauth_accounts.delete(vinculo)
            return {"user_oauth_accounts": 1}

    async with uow:
        await AnonimizaLaCuenta(_NadaLaRetiene(), [_Borrador()]).en_la_transaccion_abierta(
            uow, cuenta, datetime(2026, 12, 2)
        )

    assert vista_por_el_borrador == [(TOKEN_CIFRADO, SERVICES_ID)]
    assert await _cola(uow) == [(TOKEN_CIFRADO, SERVICES_ID)]


async def test_anonymize_retained_account_enqueues_nothing():
    """
    Given: Una cuenta con Apple que algo retiene (un torneo en juego)
    When: Se intenta anonimizar
    Then: Falla y no se encola nada (la cuenta sigue con su vínculo)
    """
    from src.modules.user.application.exceptions import AccountInActiveCompetitionError

    uow = InMemoryUnitOfWork()
    cuenta = await _cuenta(uow, con_google=False)
    retiene = AsyncMock()
    retiene.lo_que_la_retiene.return_value = ["algo"]

    with pytest.raises(AccountInActiveCompetitionError):
        async with uow:
            await AnonimizaLaCuenta(retiene, []).en_la_transaccion_abierta(
                uow, cuenta, datetime(2026, 12, 2)
            )

    assert await _cola(uow) == []


async def test_enqueued_revocation_keeps_the_apple_sub_of_the_link():
    """
    Given: Una cuenta con un Apple (con token) que se cierra
    When: Se encola su revocación
    Then: La fila lleva el sub de ese Apple: si se vuelve a vincular, no se revoca
    """
    uow = InMemoryUnitOfWork()
    cuenta = await _cuenta(uow, con_google=False)

    async with uow:
        await cierra_lo_que_no_se_probo(uow, cuenta.id)
        (fila,) = uow.apple_revocations.todas()

    assert fila.subject == "a-1"


async def test_borrar_con_una_solicitud_aprobada_a_la_vez_da_retenida():
    """
    Given: Al retirar sus solicitudes, una ya no estaba pendiente (la aprobaron a la vez)
    When: Se anonimiza la cuenta
    Then: AccountInActiveCompetitionError con lo que la retiene ahora (la mira otra vez)
    """
    from unittest.mock import AsyncMock, MagicMock

    from src.modules.user.application.exceptions import AccountInActiveCompetitionError
    from src.modules.user.application.services.actividad_de_la_cuenta import (
        SolicitudYaNoPendienteError,
    )
    from src.modules.user.application.services.anonimiza_la_cuenta import AnonimizaLaCuenta
    from src.modules.user.domain.value_objects.account_blocker import (
        AccountBlocker,
        BlockerRole,
        BlockerType,
    )

    bloqueo = AccountBlocker(BlockerType.COMPETITION, "c-1", "Copa", BlockerRole.ENROLLED)
    actividad = MagicMock()
    actividad.lo_que_la_retiene = AsyncMock(side_effect=[[], [bloqueo]])
    actividad.retira_sus_solicitudes = AsyncMock(side_effect=SolicitudYaNoPendienteError(0))

    with pytest.raises(AccountInActiveCompetitionError) as error:
        await AnonimizaLaCuenta(actividad, []).en_la_transaccion_abierta(
            MagicMock(), MagicMock(), ahora=None
        )

    assert list(error.value.blocking) == [bloqueo]


async def test_borrar_si_lo_que_la_retiene_ya_no_es_nada_sigue():
    """
    Given: Al retirar sus solicitudes, una cambió (se retiraron 2 de las demás); al volver a
           mirar, nada la retiene
    When: Se anonimiza la cuenta
    Then: Se borra sin volver a pasar, contando las 2: nunca un 409 con la lista vacía
    """
    from unittest.mock import AsyncMock, MagicMock

    from src.modules.user.application.services.actividad_de_la_cuenta import (
        SolicitudYaNoPendienteError,
    )
    from src.modules.user.application.services.anonimiza_la_cuenta import AnonimizaLaCuenta

    actividad = MagicMock()
    actividad.lo_que_la_retiene = AsyncMock(return_value=[])
    actividad.retira_sus_solicitudes = AsyncMock(side_effect=SolicitudYaNoPendienteError(2))
    uow = MagicMock()
    uow.oauth_accounts.find_by_user_id = AsyncMock(return_value=[])
    uow.users.save = AsyncMock()
    user = MagicMock()

    borradas = await AnonimizaLaCuenta(actividad, []).en_la_transaccion_abierta(
        uow, user, ahora=None
    )

    user.anonimiza.assert_called_once()
    assert actividad.retira_sus_solicitudes.await_count == 1
    assert borradas["enrollment_requests_withdrawn"] == 2
