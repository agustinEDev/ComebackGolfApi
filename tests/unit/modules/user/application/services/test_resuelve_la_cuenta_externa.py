"""
Las reglas de resolver la cuenta de una identidad externa valen para cualquier
proveedor (aquí uno de prueba, que no es Google), en este orden:

  #  Situación                                          | Resultado
  ---|----------------------------------------------------|---------------------------
  1  vínculo con ese proveedor e id                     | su cuenta (aunque el correo
                                                         | sea de otra o no verificado)
  2  sin vínculo, correo sin verificar                  | rechazo, nada escrito, al log
                                                         | como acceso rechazado
  3  sin vínculo, cuenta verificada con ese correo      | vínculo automático + aviso
                                                         | + log con el proveedor
  4  sin vínculo, cuenta SIN verificar con ese correo   | la toma: fuera los vínculos
                                                         | de antes (Google incluido)
  5  sin vínculo ni cuenta                              | alta con el vínculo
  6  cuenta desactivada con ese correo                  | ni vínculo ni toma (aunque
                                                         | tenga otro id vinculado)
  7  cuenta verificada con ese correo, ya vinculada a   | rechazo con el proveedor:
     OTRO id de ese proveedor (A), entra con B          | nada guardado, sin aviso,
                                                         | al log como acceso rechazado
  8  la misma cuenta, entra con su id de siempre (A)    | su cuenta, como el caso 1
  9  cuenta SIN verificar con ese correo, vinculada a   | la toma, como hoy: fuera A,
     otro id de ese proveedor (A), entra con B          | dentro B (la toma quita todos)
  10 el id, vinculado a la vez a OTRA cuenta            | rechazo, al log como acceso
                                                         | rechazado
  Todo rechazo al log, aunque el log esté roto: el log nunca cambia la respuesta
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.application.services.resuelve_la_cuenta_externa import (
    CorreoExternoSinVerificarError,
    CuentaYaVinculadaConOtraIdentidadError,
    ResuelveLaCuentaExterna,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from tests.unit.modules.user.application.services._proveedor_de_prueba import OTRO

pytestmark = pytest.mark.asyncio

CORREO = "ana@example.com"


def _identidad(verificado: bool = True, sub: str = "otro-de-ana") -> IdentidadExterna:
    return IdentidadExterna(
        provider=OTRO,
        subject=sub,
        email=CORREO,
        email_verified=verificado,
        first_name="Ana",
        last_name="Dueña",
    )


async def _cuenta(uow, correo=CORREO, verificada=True, activa=True, vinculos=()) -> User:
    cuenta = User.create(
        first_name="Ana",
        last_name="Dueña",
        email_str=correo,
        plain_password="SecureP@ssw0rd123!",
    )
    if verificada:
        cuenta.confirm_email_ownership()
    if not activa:
        cuenta.deactivate()
    async with uow:
        await uow.users.save(cuenta)
        for proveedor, sub in vinculos:
            await uow.oauth_accounts.save(
                UserOAuthAccount.create(
                    user_id=cuenta.id,
                    provider=proveedor,
                    provider_user_id=sub,
                    provider_email=correo,
                )
            )
    return cuenta


@pytest.fixture
def auditoria():
    return MagicMock()


@pytest.fixture
def correos():
    return AsyncMock()


@pytest.fixture
def uow():
    return InMemoryUnitOfWork()


@pytest.fixture
def resolutor(uow, auditoria, correos):
    return ResuelveLaCuentaExterna(uow, security_audit=auditoria, email_service=correos)


async def _resuelve(resolutor, identidad):
    return await resolutor.resuelve(identidad, ip_address="203.0.113.7", user_agent="Safari")


async def _vinculos(uow, cuenta) -> set:
    async with uow:
        return {
            (v.provider, v.provider_user_id)
            for v in await uow.oauth_accounts.find_by_user_id(cuenta.id)
        }


async def test_resolve_with_existing_link_returns_linked_account(
    resolutor, uow, auditoria, correos
):
    """
    Given: Una cuenta vinculada a esa identidad (con otro correo) y otra con su correo
    When: Entra con esa identidad, aunque el proveedor no verifique el correo
    Then: Su cuenta vinculada, sin vincular, crear, avisar ni apuntar nada
    """
    vinculada = await _cuenta(uow, correo="otra@example.com", vinculos=[(OTRO, "otro-de-ana")])
    await _cuenta(uow)

    cuenta = await _resuelve(resolutor, _identidad(verificado=False))

    assert cuenta.user.id == vinculada.id
    assert (cuenta.es_nueva, cuenta.vinculada, cuenta.cerrado) == (False, False, None)
    auditoria.log_oauth_account_linked.assert_not_called()
    auditoria.log_unverified_account_claimed.assert_not_called()
    assert correos.method_calls == []


async def test_resolve_with_unverified_email_and_no_link_raises(resolutor, uow):
    """
    Given: Una cuenta con ese correo, sin vínculo
    When: Entra una identidad cuyo correo el proveedor no verificó
    Then: Rechazo, con el nombre del proveedor, y nada vinculado
    """
    cuenta = await _cuenta(uow)

    with pytest.raises(CorreoExternoSinVerificarError, match="Otro email is not verified"):
        await _resuelve(resolutor, _identidad(verificado=False))

    assert await _vinculos(uow, cuenta) == set()


async def test_resolve_with_verified_account_email_links_and_logs(resolutor, uow, auditoria):
    """
    Given: Una cuenta verificada con ese correo
    When: Entra con esa identidad, con el correo verificado
    Then: Se vincula sola, y el log lo apunta como automático con su proveedor
    """
    existente = await _cuenta(uow)

    cuenta = await _resuelve(resolutor, _identidad())

    assert cuenta.user.id == existente.id
    assert (cuenta.es_nueva, cuenta.vinculada, cuenta.cerrado) == (False, True, None)
    assert await _vinculos(uow, existente) == {(OTRO, "otro-de-ana")}
    auditoria.log_oauth_account_linked.assert_called_once_with(
        provider=OTRO,
        user_id=str(existente.id.value),
        automatic=True,
        ip_address="203.0.113.7",
        user_agent="Safari",
    )
    auditoria.log_unverified_account_claimed.assert_not_called()


async def test_resolve_with_unverified_account_email_claims_it(resolutor, uow, auditoria, correos):
    """
    Given: Una cuenta SIN verificar con ese correo y un Google que dejó quien la creó
    When: Entra con la identidad del otro proveedor, con el correo verificado
    Then: Se la queda: el Google fuera, su vínculo dentro, la toma al log con «via» del
        proveedor, y el aviso de cuenta asegurada
    """
    existente = await _cuenta(uow, verificada=False, vinculos=[(OAuthProvider.GOOGLE, "g")])

    cuenta = await _resuelve(resolutor, _identidad())

    assert cuenta.cerrado is not None
    assert cuenta.cerrado.proveedores_quitados == (OAuthProvider.GOOGLE,)
    assert await _vinculos(uow, existente) == {(OTRO, "otro-de-ana")}
    assert cuenta.user.email_verified and not cuenta.user.has_password
    auditoria.log_unverified_account_claimed.assert_called_once_with(
        user_id=str(existente.id.value),
        devices_revoked=0,
        tokens_revoked=0,
        google_unlinked=1,
        via="otro",
        ip_address="203.0.113.7",
        user_agent="Safari",
    )
    correos.send_account_secured_notice.assert_awaited_once()
    assert correos.send_account_secured_notice.await_args.kwargs["via"] == "otro"


async def test_resolve_without_link_nor_account_registers(resolutor, uow):
    """
    Given: Nadie con ese correo ni ese vínculo
    When: Entra con la identidad, con el correo verificado
    Then: Una cuenta nueva, verificada y vinculada a esa identidad
    """
    cuenta = await _resuelve(resolutor, _identidad())

    assert cuenta.es_nueva and not cuenta.vinculada
    assert cuenta.user.email_verified
    assert await _vinculos(uow, cuenta.user) == {(OTRO, "otro-de-ana")}


async def test_resolve_with_deactivated_account_does_not_link(resolutor, uow, auditoria):
    """
    Given: Una cuenta desactivada y sin verificar con ese correo, con un Google
    When: Entra con la identidad, con el correo verificado
    Then: Se devuelve tal cual (quien emite la sesión da el 403): ni vínculo ni toma
    """
    existente = await _cuenta(
        uow, verificada=False, activa=False, vinculos=[(OAuthProvider.GOOGLE, "g")]
    )

    cuenta = await _resuelve(resolutor, _identidad())

    assert (cuenta.vinculada, cuenta.cerrado) == (False, None)
    assert await _vinculos(uow, existente) == {(OAuthProvider.GOOGLE, "g")}
    auditoria.log_oauth_account_linked.assert_not_called()


async def test_resolve_with_concurrent_link_to_other_account_raises(resolutor, uow):
    """
    Given: Una cuenta con ese correo; la identidad, vinculada a la vez a OTRA cuenta
    When: Resuelve (la primera búsqueda no la vio: llegó a la vez)
    Then: Rechazo con el nombre del proveedor, sin duplicar el vínculo
    """
    await _cuenta(uow)
    otra = await _cuenta(uow, correo="otra@example.com")
    buscar = uow.oauth_accounts.find_by_provider_and_provider_user_id
    llamadas = []

    async def a_la_vez(proveedor, sub):
        llamadas.append(proveedor)
        if len(llamadas) == 1:
            await uow.oauth_accounts.save(
                UserOAuthAccount.create(
                    user_id=otra.id,
                    provider=proveedor,
                    provider_user_id=sub,
                    provider_email="otra@example.com",
                )
            )
            return None
        return await buscar(proveedor, sub)

    uow.oauth_accounts.find_by_provider_and_provider_user_id = a_la_vez

    with pytest.raises(ValueError, match="Otro account already linked to another user"):
        await _resuelve(resolutor, _identidad())


async def test_resolve_with_verified_account_linked_to_other_subject_raises(
    resolutor, uow, auditoria, correos
):
    """
    Given: Una cuenta verificada con ese correo, ya vinculada a OTRO id del proveedor (A)
    When: Entra con otro id del mismo proveedor (B) cuyo correo verificado es el suyo
    Then: Rechazo con el proveedor y la cuenta; el vínculo de A intacto, B sin vincular,
        sin avisos, sin log de vínculo ni de toma, y el acceso rechazado al log
    """
    existente = await _cuenta(uow, vinculos=[(OTRO, "a-de-ana")])

    with pytest.raises(CuentaYaVinculadaConOtraIdentidadError) as error:
        await _resuelve(resolutor, _identidad(sub="b-de-ana"))

    assert error.value.provider == OTRO
    assert error.value.user_id == existente.id
    assert await _vinculos(uow, existente) == {(OTRO, "a-de-ana")}
    assert correos.method_calls == []
    auditoria.log_oauth_account_linked.assert_not_called()
    auditoria.log_unverified_account_claimed.assert_not_called()
    auditoria.log_login_attempt.assert_called_once_with(
        user_id=str(existente.id.value),
        email=CORREO,
        success=False,
        failure_reason="otro account linked to another otro identity",
        ip_address="203.0.113.7",
        user_agent="Safari",
    )


async def test_resolve_with_other_subject_and_broken_log_still_raises(resolutor, uow, auditoria):
    """
    Given: Una cuenta verificada vinculada a A, y el log de seguridad roto
    When: Entra con B
    Then: El mismo rechazo: el log nunca cambia la respuesta
    """
    await _cuenta(uow, vinculos=[(OTRO, "a-de-ana")])
    auditoria.log_login_attempt.side_effect = RuntimeError("log caído")

    with pytest.raises(CuentaYaVinculadaConOtraIdentidadError):
        await _resuelve(resolutor, _identidad(sub="b-de-ana"))


async def test_resolve_with_verified_account_and_its_own_subject_signs_in(
    resolutor, uow, auditoria
):
    """
    Given: Una cuenta verificada vinculada a A
    When: Entra con A
    Then: Su cuenta, sin vincular de nuevo ni rechazo
    """
    existente = await _cuenta(uow, vinculos=[(OTRO, "a-de-ana")])

    cuenta = await _resuelve(resolutor, _identidad(sub="a-de-ana"))

    assert cuenta.user.id == existente.id
    assert (cuenta.es_nueva, cuenta.vinculada, cuenta.cerrado) == (False, False, None)
    auditoria.log_login_attempt.assert_not_called()


async def test_resolve_with_verified_account_linked_to_other_provider_links(resolutor, uow):
    """
    Given: Una cuenta verificada vinculada a Google (otro proveedor)
    When: Entra con la identidad del proveedor de prueba
    Then: Se vincula: la regla es por proveedor, no por cuenta
    """
    existente = await _cuenta(uow, vinculos=[(OAuthProvider.GOOGLE, "g")])

    cuenta = await _resuelve(resolutor, _identidad())

    assert cuenta.vinculada
    assert await _vinculos(uow, existente) == {
        (OAuthProvider.GOOGLE, "g"),
        (OTRO, "otro-de-ana"),
    }


async def test_resolve_with_unverified_account_linked_to_other_subject_claims_it(
    resolutor, uow, auditoria
):
    """
    Given: Una cuenta SIN verificar con ese correo, vinculada a A (lo dejó quien la creó)
    When: Entra con B, con el correo verificado
    Then: La toma, como hoy: A fuera, B dentro, sin rechazo
    """
    existente = await _cuenta(uow, verificada=False, vinculos=[(OTRO, "a-de-ana")])

    cuenta = await _resuelve(resolutor, _identidad(sub="b-de-ana"))

    assert cuenta.cerrado is not None
    assert cuenta.cerrado.proveedores_quitados == (OTRO,)
    assert await _vinculos(uow, existente) == {(OTRO, "b-de-ana")}
    auditoria.log_login_attempt.assert_not_called()


async def test_resolve_with_unverified_email_logs_the_refused_sign_in(resolutor, uow, auditoria):
    """
    Given: Una cuenta con ese correo, sin vínculo
    When: Entra una identidad cuyo correo el proveedor no verificó
    Then: El acceso rechazado al log, sin cuenta (no se resolvió ninguna) y con su motivo
    """
    await _cuenta(uow)

    with pytest.raises(CorreoExternoSinVerificarError):
        await _resuelve(resolutor, _identidad(verificado=False))

    auditoria.log_login_attempt.assert_called_once_with(
        user_id=None,
        email=CORREO,
        success=False,
        failure_reason="otro email not verified",
        ip_address="203.0.113.7",
        user_agent="Safari",
    )


async def test_resolve_with_unverified_email_and_broken_log_still_raises(resolutor, uow, auditoria):
    """
    Given: El log de seguridad roto
    When: Entra una identidad cuyo correo el proveedor no verificó
    Then: El mismo rechazo
    """
    auditoria.log_login_attempt.side_effect = RuntimeError("log caído")

    with pytest.raises(CorreoExternoSinVerificarError):
        await _resuelve(resolutor, _identidad(verificado=False))


def _vinculada_a_la_vez(uow, otra):
    """La primera búsqueda no ve el vínculo; justo después, ya es de OTRA cuenta."""
    buscar = uow.oauth_accounts.find_by_provider_and_provider_user_id
    llamadas = []

    async def a_la_vez(proveedor, sub):
        llamadas.append(proveedor)
        if len(llamadas) == 1:
            await uow.oauth_accounts.save(
                UserOAuthAccount.create(
                    user_id=otra.id,
                    provider=proveedor,
                    provider_user_id=sub,
                    provider_email="otra@example.com",
                )
            )
            return None
        return await buscar(proveedor, sub)

    return a_la_vez


async def test_resolve_with_concurrent_link_to_other_account_logs_the_refused_sign_in(
    resolutor, uow, auditoria
):
    """
    Given: Una cuenta con ese correo; la identidad, vinculada a la vez a OTRA cuenta
    When: Resuelve
    Then: El acceso rechazado al log, con la cuenta de ese correo y su motivo
    """
    cuenta = await _cuenta(uow)
    otra = await _cuenta(uow, correo="otra@example.com")
    uow.oauth_accounts.find_by_provider_and_provider_user_id = _vinculada_a_la_vez(uow, otra)

    with pytest.raises(ValueError, match="Otro account already linked to another user"):
        await _resuelve(resolutor, _identidad())

    auditoria.log_login_attempt.assert_called_once_with(
        user_id=str(cuenta.id.value),
        email=CORREO,
        success=False,
        failure_reason="otro identity linked to another account",
        ip_address="203.0.113.7",
        user_agent="Safari",
    )


async def test_resolve_with_concurrent_link_and_broken_log_still_raises(resolutor, uow, auditoria):
    """
    Given: La identidad, vinculada a la vez a OTRA cuenta, y el log de seguridad roto
    When: Resuelve
    Then: El mismo rechazo
    """
    await _cuenta(uow)
    otra = await _cuenta(uow, correo="otra@example.com")
    uow.oauth_accounts.find_by_provider_and_provider_user_id = _vinculada_a_la_vez(uow, otra)
    auditoria.log_login_attempt.side_effect = RuntimeError("log caído")

    with pytest.raises(ValueError, match="Otro account already linked to another user"):
        await _resuelve(resolutor, _identidad())


async def test_resolve_with_deactivated_account_linked_to_other_subject_returns_it(
    resolutor, uow, auditoria
):
    """
    Given: Una cuenta verificada y DESACTIVADA con ese correo, vinculada a A
    When: Entra con B
    Then: Se devuelve tal cual, sin rechazo de vínculo (quien emite la sesión da el 403):
        la desactivación va antes
    """
    existente = await _cuenta(uow, activa=False, vinculos=[(OTRO, "a-de-ana")])

    cuenta = await _resuelve(resolutor, _identidad(sub="b-de-ana"))

    assert cuenta.user.id == existente.id
    assert (cuenta.vinculada, cuenta.cerrado) == (False, None)
    assert await _vinculos(uow, existente) == {(OTRO, "a-de-ana")}
    auditoria.log_login_attempt.assert_not_called()
