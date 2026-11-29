"""
El historial de contraseñas, sin huecos (batería del Kind antes de la v2.83.0).

Dos huecos que ya estaban en PRO: la recuperación no miraba el historial (ADR-029:
solo guardaba), y la contraseña del alta no entraba en él, así que en el primer
cambio se podía volver a ella. Decidido el 30 nov 2026: en los dos sitios la nueva
se compara con la actual y con las recientes, y al cambiarla la que se va entra en
el historial si no estaba. Cubre las altas nuevas y a quien ya existía, sin migrar.

| Caso | Dónde        | Situación                                   | Resultado                         |
|------|--------------|---------------------------------------------|-----------------------------------|
| H1   | Seguridad    | la nueva es la actual (la del alta)          | PASSWORD_REUSED                   |
| H2   | Seguridad    | alta A, cambio a B, volver a A               | PASSWORD_REUSED                   |
| H3   | Seguridad    | sin historial, de A a B                      | historial: A (antes) y B          |
| H4   | Seguridad    | la que se va ya estaba en el historial       | no se duplica: solo entra la nueva|
| H5   | Recuperación | la nueva es la actual                        | PASSWORD_REUSED y el enlace vale  |
| H6   | Recuperación | una de las recientes                         | PASSWORD_REUSED                   |
| H7   | Recuperación | una nueva                                    | vale; historial: la que se va y B |
| H8   | Recuperación | cuenta sin contraseña (solo Google)          | vale; solo entra la nueva         |
| H9   | Seguridad    | una más antigua que las 5 que se miran       | se permite                        |
| H10  | Recuperación | 3 rechazos con el mismo enlace               | el enlace se gasta                |
| H11  | Recuperación | 2 rechazos y luego una nueva                 | vale                              |
| H12  | Recuperación | 3 rechazos con un enlace y luego otro nuevo  | el nuevo vale (cuenta por enlace) |

| H13  | Recuperación | la contraseña cambia mientras se comprueba   | enlace gastado, nada cambia       |
| H14  | Recuperación | la actual ya está en el historial            | un bcrypt por hash, sin repetir   |
| H15  | Seguridad    | la nueva es la actual                        | rechazada sin ningún bcrypt más   |

H13-H15, de las revisiones de esta PR. H10-H12, del revisor de seguridad: sin tope, un enlace válido era un oráculo de la
contraseña actual durante su hora de vida. Decidido: al tercer rechazo, se gasta.
"""

from itertools import pairwise
from unittest.mock import AsyncMock

import pytest

from src.config.rechazos_del_enlace_de_recuperacion import RechazosDelEnlaceEnMemoria
from src.modules.user.application.dto.user_dto import (
    ResetPasswordRequestDTO,
    UpdateSecurityRequestDTO,
)
from src.modules.user.application.services import historial_de_contrasenas
from src.modules.user.application.use_cases import reset_password_use_case
from src.modules.user.application.use_cases.reset_password_use_case import (
    ResetPasswordUseCase,
)
from src.modules.user.application.use_cases.update_security_use_case import (
    UpdateSecurityUseCase,
)
from src.modules.user.domain.entities.password_history import CONTRASENAS_QUE_NO_SE_REPITEN
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.exceptions.invalid_reset_token_error import InvalidResetTokenError
from src.modules.user.domain.value_objects.password import InvalidPasswordError, Password
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.infrastructure.security.security_audit_logger import SecurityAuditLogger

pytestmark = pytest.mark.asyncio

A = "Pr1mera!Clave-Larga"
B = "S3gunda!Clave-Larga"


def _seguridad(uow: InMemoryUnitOfWork) -> UpdateSecurityUseCase:
    return UpdateSecurityUseCase(uow, security_audit=SecurityAuditLogger())


def _recuperacion(
    uow: InMemoryUnitOfWork, rechazos: RechazosDelEnlaceEnMemoria | None = None
) -> ResetPasswordUseCase:
    return ResetPasswordUseCase(
        uow,
        AsyncMock(),
        security_audit=SecurityAuditLogger(),
        rechazos=rechazos or RechazosDelEnlaceEnMemoria(),
    )


async def _alta(uow: InMemoryUnitOfWork, contrasena: str | None = A) -> User:
    user = User.create(
        first_name="Ana",
        last_name="Prueba",
        email_str="ana.historial@example.com",
        plain_password=contrasena or A,
    )
    user.confirm_email_ownership()
    if contrasena is None:
        # Solo Google: sin contraseña (como la deja `User` en el alta con Google)
        user = User(**{**_campos(user), "password": None})
    async with uow:
        await uow.users.save(user)
        await uow.commit()
    return user


def _campos(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "password": user.password,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email_verified": user.email_verified,
        "country_code": user.country_code,
        "gender": user.gender,
    }


async def _cambia(uow, user: User, actual: str, nueva: str) -> None:
    await _seguridad(uow).execute(
        str(user.id.value),
        UpdateSecurityRequestDTO(
            current_password=actual,
            new_email=None,
            new_password=nueva,
            confirm_password=nueva,
        ),
    )


async def _enlace(uow, user: User) -> str:
    async with uow:
        guardado = await uow.users.find_by_id(user.id)
        token = guardado.generate_password_reset_token()
        await uow.users.save(guardado)
        await uow.commit()
    return token


async def _recupera(uow, token: str, nueva: str, rechazos=None) -> None:
    await _recuperacion(uow, rechazos).execute(
        ResetPasswordRequestDTO(token=token, new_password=nueva)
    )


async def _rechazada(uow, token: str, rechazos) -> None:
    with pytest.raises(InvalidPasswordError):
        await _recupera(uow, token, A, rechazos)


async def _historial(uow, user: User) -> list:
    async with uow:
        return await uow.password_history.find_recent_by_user(user.id, limit=50)


def _verifica(registro, contrasena: str) -> bool:
    return Password(registro.password_hash).verify(contrasena)


async def test_h1_en_seguridad_no_vale_la_actual_puesta_en_el_alta():
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)

    with pytest.raises(InvalidPasswordError) as error:
        await _cambia(uow, user, A, A)

    assert error.value.error_code == "PASSWORD_REUSED"


async def test_h2_en_seguridad_no_se_vuelve_a_la_del_alta():
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)
    await _cambia(uow, user, A, B)

    with pytest.raises(InvalidPasswordError) as error:
        await _cambia(uow, user, B, A)

    assert error.value.error_code == "PASSWORD_REUSED"


async def test_h3_sin_historial_la_que_se_va_entra_antes_que_la_nueva():
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)

    await _cambia(uow, user, A, B)

    nueva, saliente = await _historial(uow, user)  # más reciente primero
    assert _verifica(nueva, B)
    assert _verifica(saliente, A)
    assert saliente.created_at < nueva.created_at


async def test_h4_la_que_se_va_ya_en_el_historial_no_se_duplica():
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)
    await _cambia(uow, user, A, B)  # historial: A y B; la actual (B) ya está

    await _cambia(uow, user, B, "T3rcera!Clave-Larga")

    assert len(await _historial(uow, user)) == 3


async def test_h5_en_la_recuperacion_no_vale_la_actual_y_el_enlace_sigue_valiendo():
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)
    token = await _enlace(uow, user)

    with pytest.raises(InvalidPasswordError) as error:
        await _recupera(uow, token, A)

    assert error.value.error_code == "PASSWORD_REUSED"
    # El enlace no se ha gastado: puede elegir otra con el mismo
    await _recupera(uow, token, B)
    async with uow:
        assert (await uow.users.find_by_id(user.id)).verify_password(B)


async def test_h6_en_la_recuperacion_no_vale_una_reciente():
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)
    await _cambia(uow, user, A, B)
    token = await _enlace(uow, user)

    with pytest.raises(InvalidPasswordError) as error:
        await _recupera(uow, token, A)

    assert error.value.error_code == "PASSWORD_REUSED"


async def test_h7_la_recuperacion_guarda_la_que_se_va_y_la_nueva():
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)
    token = await _enlace(uow, user)

    await _recupera(uow, token, B)

    nueva, saliente = await _historial(uow, user)
    assert _verifica(nueva, B)
    assert _verifica(saliente, A)


async def test_h8_recuperacion_en_una_cuenta_sin_contrasena_solo_guarda_la_nueva():
    uow = InMemoryUnitOfWork()
    user = await _alta(uow, contrasena=None)
    token = await _enlace(uow, user)

    await _recupera(uow, token, B)

    (unica,) = await _historial(uow, user)
    assert _verifica(unica, B)


async def test_h9_una_mas_antigua_que_las_que_se_miran_se_permite():
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)
    anteriores = [A] + [f"Clave{n}!Larga-Segura" for n in range(CONTRASENAS_QUE_NO_SE_REPITEN)]
    for actual, nueva in pairwise(anteriores):
        await _cambia(uow, user, actual, nueva)

    # A quedó fuera de las 5 que se miran (la actual y las 4 anteriores)
    await _cambia(uow, user, anteriores[-1], A)

    async with uow:
        assert (await uow.users.find_by_id(user.id)).verify_password(A)


async def test_h10_al_tercer_rechazo_el_enlace_se_gasta():
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)
    token = await _enlace(uow, user)
    rechazos = RechazosDelEnlaceEnMemoria()
    for _ in range(3):
        await _rechazada(uow, token, rechazos)

    with pytest.raises(InvalidResetTokenError):
        await _recupera(uow, token, B, rechazos)

    async with uow:
        assert (await uow.users.find_by_id(user.id)).verify_password(A)


async def test_h11_con_dos_rechazos_el_enlace_sigue_valiendo():
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)
    token = await _enlace(uow, user)
    rechazos = RechazosDelEnlaceEnMemoria()
    for _ in range(2):
        await _rechazada(uow, token, rechazos)

    await _recupera(uow, token, B, rechazos)

    async with uow:
        assert (await uow.users.find_by_id(user.id)).verify_password(B)


async def test_h12_un_enlace_nuevo_empieza_de_cero():
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)
    rechazos = RechazosDelEnlaceEnMemoria()
    gastado = await _enlace(uow, user)
    for _ in range(3):
        await _rechazada(uow, gastado, rechazos)

    nuevo = await _enlace(uow, user)
    await _rechazada(uow, nuevo, rechazos)
    await _recupera(uow, nuevo, B, rechazos)

    async with uow:
        assert (await uow.users.find_by_id(user.id)).verify_password(B)


async def test_h13_si_la_contrasena_cambia_mientras_se_comprueba_el_enlace_se_gasta(monkeypatch):
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)
    token = await _enlace(uow, user)
    real = reset_password_use_case.run_bcrypt

    async def y_entretanto_un_cambio_de_seguridad(funcion, *args, **kwargs):
        resultado = await real(funcion, *args, **kwargs)
        async with uow:
            otro = await uow.users.find_by_id(user.id)
            otro.change_password(Password.from_plain_text(B))
            await uow.users.save(otro)
            await uow.commit()
        return resultado

    # El hash de la nueva es el último bcrypt antes del bloqueo
    monkeypatch.setattr(reset_password_use_case, "run_bcrypt", y_entretanto_un_cambio_de_seguridad)

    with pytest.raises(InvalidResetTokenError):
        await _recupera(uow, token, B)

    async with uow:
        guardado = await uow.users.find_by_id(user.id)
        assert guardado.password_reset_token is None
        assert guardado.verify_password(B)  # la del cambio de seguridad, no otra


def _cuenta_los_bcrypt(monkeypatch) -> list:
    llamadas: list = []
    real = historial_de_contrasenas.run_bcrypt

    async def contando(funcion, *args, **kwargs):
        llamadas.append(funcion)
        return await real(funcion, *args, **kwargs)

    monkeypatch.setattr(historial_de_contrasenas, "run_bcrypt", contando)
    return llamadas


async def test_h14_la_actual_ya_en_el_historial_no_se_comprueba_dos_veces(monkeypatch):
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)
    await _cambia(uow, user, A, B)  # historial: A y B; la actual (B) es la última
    token = await _enlace(uow, user)
    llamadas = _cuenta_los_bcrypt(monkeypatch)

    await _recupera(uow, token, "T3rcera!Clave-Larga")

    assert len(llamadas) == 2  # B y A, no B dos veces


async def test_h15_en_seguridad_la_actual_se_rechaza_sin_ningun_bcrypt_mas(monkeypatch):
    uow = InMemoryUnitOfWork()
    user = await _alta(uow)
    llamadas = _cuenta_los_bcrypt(monkeypatch)

    with pytest.raises(InvalidPasswordError):
        await _cambia(uow, user, A, A)

    assert llamadas == []
