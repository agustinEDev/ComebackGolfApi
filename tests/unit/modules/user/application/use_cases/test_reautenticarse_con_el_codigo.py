"""
Reautenticarse sin contraseña con el código del correo (ADR-061, 3 dic 2026).

Pedir el código (RequestReauthenticationCodeUseCase):

| Caso | Cuenta                              | Resultado                                         |
|------|-------------------------------------|---------------------------------------------------|
| Q1   | sin contraseña, verificada          | hash del código con su propósito, 10 min, correo  |
| Q2   | con contraseña                      | AccountHasPasswordError; nada guardado ni enviado |
| Q3   | sin contraseña, sin verificar       | ReauthenticationNeedsVerifiedEmailError           |
| Q4   | no existe                           | UserNotFoundError                                 |
| Q5   | el correo no sale                   | ReauthenticationCodeNotSentError (guardado)       |

Canjearlo (ReauthenticateUseCase con `code`):

| Caso | Situación                                  | Resultado                                     |
|------|--------------------------------------------|-----------------------------------------------|
| V1   | el código bueno, en plazo                  | vale y se gasta                               |
| V2   | el mismo otra vez                          | InvalidReauthenticationCodeError              |
| V3   | uno equivocado                             | Invalid...; un fallo más; al log              |
| V4   | el quinto fallo                            | el código se anula: ni el bueno vale ya       |
| V5   | caducado (10 min y 1 s)                    | Invalid...                                    |
| V6   | sin código pedido                          | Invalid...                                    |
| V7   | el de BORRAR la cuenta                     | Invalid... (otro propósito)                   |
| V8   | `code` a una cuenta con contraseña         | AccountHasPasswordError                       |
| V9   | `password` a una cuenta sin ella           | AccountWithoutPasswordError                   |
| V10  | la contraseña la puso a mitad              | AccountHasPasswordError; el código no se gasta|
| V11  | con contraseña, la buena                   | vale (como antes)                             |
"""

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from pydantic import ValidationError

from src.modules.user.application.dto.oauth_dto import ReauthenticateRequestDTO
from src.modules.user.application.use_cases.reauthenticate_use_case import (
    AccountWithoutPasswordError,
    InvalidReauthenticationCodeError,
    ReauthenticateUseCase,
)
from src.modules.user.application.use_cases.request_reauthentication_code_use_case import (
    ReauthenticationCodeNotSentError,
    ReauthenticationNeedsVerifiedEmailError,
    RequestReauthenticationCodeUseCase,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import InvalidCredentialsError, UserNotFoundError
from src.modules.user.domain.exceptions import AccountHasPasswordError
from src.modules.user.domain.value_objects.codigo_de_borrado import (
    PropositoDelCodigo,
    codigo_casa,
    hash_del_codigo,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.unit.modules.user.apple_de_prueba import cuenta

pytestmark = pytest.mark.asyncio

AHORA = ahora_utc_sin_zona()
CONTRASENA = "SecureP@ssw0rd123!"


async def _guardada(uow, user) -> User:
    async with uow:
        return await uow.users.find_by_id(user.id)


async def _con(uow, user) -> User:
    async with uow:
        await uow.users.save(user)
    return user


def _pide(uow, envia=True, reloj=lambda: AHORA):
    correo = Mock()
    correo.send_reauthentication_code = AsyncMock(return_value=envia)
    return RequestReauthenticationCodeUseCase(uow, correo, reloj=reloj), correo


def _canjea(uow, reloj=lambda: AHORA, audit=None) -> ReauthenticateUseCase:
    return ReauthenticateUseCase(uow, security_audit=audit or MagicMock(), reloj=reloj)


# --- Pedir el código ---


async def test_q1_request_without_password_stores_purposed_hash_and_emails_the_code():
    """
    Given: Una cuenta sin contraseña, verificada
    When: Pide el código
    Then: El correo lleva 6 cifras; se guarda su hash de reautenticarse (no el de borrar),
          10 minutos y sin fallos; la respuesta dice cuánto vale
    """
    uow = InMemoryUnitOfWork()
    user = await _con(uow, cuenta(con_contrasena=False))
    caso, correo = _pide(uow)

    respuesta = await caso.execute(str(user.id))

    assert respuesta.expires_in == 600
    destino, nombre, codigo = correo.send_reauthentication_code.call_args.args
    assert (destino, nombre) == ("ana@example.com", "Ana")
    assert len(codigo) == 6 and codigo.isdigit()
    guardada = await _guardada(uow, user)
    assert guardada.deletion_code_hash != codigo
    assert codigo_casa(codigo, guardada.deletion_code_hash, PropositoDelCodigo.REAUTENTICAR)
    assert not codigo_casa(codigo, guardada.deletion_code_hash)
    assert guardada.deletion_code_expires_at == AHORA + timedelta(minutes=10)
    assert guardada.deletion_code_attempts == 0
    assert codigo not in respuesta.message


async def test_q2_request_with_password_is_refused_and_sends_nothing():
    """Given una cuenta con contraseña / When pide el código / Then AccountHasPasswordError."""
    uow = InMemoryUnitOfWork()
    user = await _con(uow, cuenta())
    caso, correo = _pide(uow)

    with pytest.raises(AccountHasPasswordError):
        await caso.execute(str(user.id))

    correo.send_reauthentication_code.assert_not_awaited()
    assert (await _guardada(uow, user)).deletion_code_hash is None


async def test_q3_request_with_unverified_email_is_refused_and_sends_nothing():
    """Given sin contraseña y sin verificar / When pide el código / Then rechazado."""
    uow = InMemoryUnitOfWork()
    user = await _con(uow, cuenta(con_contrasena=False, verificada=False))
    caso, correo = _pide(uow)

    with pytest.raises(ReauthenticationNeedsVerifiedEmailError):
        await caso.execute(str(user.id))

    correo.send_reauthentication_code.assert_not_awaited()
    assert (await _guardada(uow, user)).deletion_code_hash is None


async def test_q4_request_for_a_missing_account_is_refused():
    """Given una cuenta que no existe / When pide el código / Then UserNotFoundError."""
    caso, correo = _pide(InMemoryUnitOfWork())

    with pytest.raises(UserNotFoundError):
        await caso.execute(str(UserId.generate()))

    correo.send_reauthentication_code.assert_not_awaited()


async def test_q5_request_when_the_email_fails_raises_and_keeps_the_code():
    """
    Given: El proveedor de correo no lo acepta
    When: Pide el código
    Then: ReauthenticationCodeNotSentError; el hash queda guardado (pedir otro lo sustituye)
    """
    uow = InMemoryUnitOfWork()
    user = await _con(uow, cuenta(con_contrasena=False))
    caso, _ = _pide(uow, envia=False)

    with pytest.raises(ReauthenticationCodeNotSentError):
        await caso.execute(str(user.id))

    assert (await _guardada(uow, user)).deletion_code_hash is not None


async def test_q6_request_when_the_email_service_raises_is_not_sent():
    """Given el servicio de correo explota / When pide el código / Then NotSent, sin más."""
    uow = InMemoryUnitOfWork()
    user = await _con(uow, cuenta(con_contrasena=False))
    caso, correo = _pide(uow)
    correo.send_reauthentication_code.side_effect = RuntimeError("smtp")

    with pytest.raises(ReauthenticationCodeNotSentError):
        await caso.execute(str(user.id))


# --- Canjearlo ---


async def _con_codigo(uow, *, proposito=PropositoDelCodigo.REAUTENTICAR, codigo="042137"):
    user = cuenta(con_contrasena=False)
    user.guarda_el_codigo_de_borrado(
        hash_del_codigo(codigo, proposito), AHORA, dura=timedelta(minutes=10)
    )
    return await _con(uow, user)


def _con_el(codigo: str) -> ReauthenticateRequestDTO:
    return ReauthenticateRequestDTO(code=codigo)


async def test_v1_the_right_code_passes_and_is_spent():
    """Given un código pedido / When se canjea el bueno / Then vale y ya no hay código."""
    uow = InMemoryUnitOfWork()
    user = await _con_codigo(uow)

    await _canjea(uow).execute(_con_el("042137"), str(user.id))

    assert (await _guardada(uow, user)).deletion_code_hash is None


async def test_v2_the_same_code_twice_is_refused():
    """Given un código ya canjeado / When se canjea otra vez / Then rechazado."""
    uow = InMemoryUnitOfWork()
    user = await _con_codigo(uow)
    await _canjea(uow).execute(_con_el("042137"), str(user.id))

    with pytest.raises(InvalidReauthenticationCodeError):
        await _canjea(uow).execute(_con_el("042137"), str(user.id))


async def test_v3_a_wrong_code_counts_a_failure_and_goes_to_the_log():
    """Given un código pedido / When llega otro / Then rechazado, un fallo más, al log."""
    uow, audit = InMemoryUnitOfWork(), MagicMock()
    user = await _con_codigo(uow)

    with pytest.raises(InvalidReauthenticationCodeError):
        await _canjea(uow, audit=audit).execute(_con_el("999999"), str(user.id))

    guardada = await _guardada(uow, user)
    assert guardada.deletion_code_attempts == 1
    assert guardada.deletion_code_hash is not None
    kwargs = audit.log_security_change_failed.call_args.kwargs
    assert kwargs["reason"] == "wrong_reauthentication_code"
    assert "999999" not in str(audit.mock_calls)


async def test_v4_the_fifth_failure_voids_the_code():
    """Given cinco fallos / When llega el bueno / Then ya no vale: el código se anuló."""
    uow = InMemoryUnitOfWork()
    user = await _con_codigo(uow)
    for _ in range(5):
        with pytest.raises(InvalidReauthenticationCodeError):
            await _canjea(uow).execute(_con_el("999999"), str(user.id))

    with pytest.raises(InvalidReauthenticationCodeError):
        await _canjea(uow).execute(_con_el("042137"), str(user.id))
    assert (await _guardada(uow, user)).deletion_code_hash is None


async def test_v5_an_expired_code_is_refused():
    """Given un código de hace 10 min y 1 s / When se canjea / Then rechazado."""
    uow = InMemoryUnitOfWork()
    user = await _con_codigo(uow)
    tarde = AHORA + timedelta(minutes=10, seconds=1)

    with pytest.raises(InvalidReauthenticationCodeError):
        await _canjea(uow, reloj=lambda: tarde).execute(_con_el("042137"), str(user.id))


async def test_v6_without_a_requested_code_is_refused_and_logged():
    """Given ningún código pedido / When llega uno / Then rechazado y al log."""
    uow, audit = InMemoryUnitOfWork(), MagicMock()
    user = await _con(uow, cuenta(con_contrasena=False))

    with pytest.raises(InvalidReauthenticationCodeError):
        await _canjea(uow, audit=audit).execute(_con_el("042137"), str(user.id))

    audit.log_security_change_failed.assert_called_once()


async def test_v7_the_deletion_code_does_not_reauthenticate():
    """Given un código de BORRAR la cuenta / When se canjea para reautenticarse / Then no."""
    uow = InMemoryUnitOfWork()
    user = await _con_codigo(uow, proposito=PropositoDelCodigo.BORRAR_LA_CUENTA)

    with pytest.raises(InvalidReauthenticationCodeError):
        await _canjea(uow).execute(_con_el("042137"), str(user.id))


async def test_v8_a_code_for_an_account_with_password_is_refused():
    """Given una cuenta con contraseña / When llega `code` / Then AccountHasPasswordError."""
    uow = InMemoryUnitOfWork()
    user = await _con(uow, cuenta())

    with pytest.raises(AccountHasPasswordError):
        await _canjea(uow).execute(_con_el("042137"), str(user.id))


async def test_v9_a_password_for_an_account_without_one_is_refused():
    """Given una cuenta sin contraseña / When llega `password` / Then AccountWithoutPassword."""
    uow = InMemoryUnitOfWork()
    user = await _con(uow, cuenta(con_contrasena=False))

    with pytest.raises(AccountWithoutPasswordError):
        await _canjea(uow).execute(ReauthenticateRequestDTO(password="x"), str(user.id))


async def test_v10_a_password_set_meanwhile_refuses_and_keeps_the_code():
    """
    Given: Un código bueno, y la cuenta se pone contraseña mientras bcrypt lo comprueba
    When: Se gasta con la fila bloqueada
    Then: AccountHasPasswordError y el código no se gasta
    """
    uow = InMemoryUnitOfWork()
    user = await _con_codigo(uow)
    bloquea = uow.users.find_by_id_for_update

    async def con_contrasena_puesta(user_id):
        bloqueada = await bloquea(user_id)
        bloqueada.change_password(CONTRASENA)
        return bloqueada

    uow.users.find_by_id_for_update = con_contrasena_puesta

    with pytest.raises(AccountHasPasswordError):
        await _canjea(uow).execute(_con_el("042137"), str(user.id))

    uow.users.find_by_id_for_update = bloquea
    assert (await _guardada(uow, user)).deletion_code_hash is not None


async def test_v11_with_password_the_right_one_still_passes():
    """Given una cuenta con contraseña / When llega la buena / Then vale, como antes."""
    uow = InMemoryUnitOfWork()
    user = await _con(uow, cuenta())

    await _canjea(uow).execute(ReauthenticateRequestDTO(password=CONTRASENA), str(user.id))

    with pytest.raises(InvalidCredentialsError):
        await _canjea(uow).execute(ReauthenticateRequestDTO(password="Otra-1234!"), str(user.id))


@pytest.mark.parametrize(
    "cuerpo",
    [{}, {"password": "x", "code": "042137"}, {"code": "42137"}, {"code": "04213a"}],
)
async def test_the_body_needs_exactly_one_valid_confirmation(cuerpo):
    """Given ni uno, los dos, o un código que no son 6 cifras / When se valida / Then 422."""
    with pytest.raises(ValidationError):
        ReauthenticateRequestDTO(**cuerpo)


async def test_v12_a_code_replaced_meanwhile_is_refused_and_the_new_one_kept():
    """
    Given: Un código bueno, y otro pedido mientras bcrypt comprobaba el primero
    When: Se gasta con la fila bloqueada
    Then: InvalidReauthenticationCodeError, y el nuevo sigue guardado: una sola vez, y el
          que valía ya no es ese
    """
    uow = InMemoryUnitOfWork()
    user = await _con_codigo(uow)
    bloquea = uow.users.find_by_id_for_update

    async def con_otro_pedido(user_id):
        bloqueada = await bloquea(user_id)
        bloqueada.guarda_el_codigo_de_borrado("otro-hash", AHORA, dura=timedelta(minutes=10))
        return bloqueada

    uow.users.find_by_id_for_update = con_otro_pedido

    with pytest.raises(InvalidReauthenticationCodeError):
        await _canjea(uow).execute(_con_el("042137"), str(user.id))

    uow.users.find_by_id_for_update = bloquea
    assert (await _guardada(uow, user)).deletion_code_hash == "otro-hash"
