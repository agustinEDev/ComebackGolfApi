"""
El historial de contraseñas se purga al año (auditoría v2, DB-F06).

El código decía «limpieza automática de registros antiguos (>1 año)» y nada la hacía:
los hashes viejos se quedaban para siempre. Ahora, al guardar una contraseña nueva, se
borran las de esa cuenta con más de un año, salvo las 5 más recientes, que son las que
mira el cambio de seguridad para no repetir una contraseña.

| Caso | Historial de la cuenta antes de guardar         | Queda después de guardar la nueva          |
|------|-------------------------------------------------|--------------------------------------------|
| P1   | 4 recientes y 3 de hace dos años                | la nueva, la que se va y las 4 recientes   |
| P2   | 6 de hace dos años                              | la nueva y las 4 viejas más recientes      |
| P3   | 2 recientes                                     | la nueva, la que se va y las 2             |
| P4   | 6 de hace dos años de OTRA cuenta               | las 6 de la otra cuenta, intactas          |
| P5   | lo mismo que P1, restableciendo la contraseña   | lo mismo que P1                            |

La actual de la cuenta no está en el historial sembrado: al cambiarla entra como «la
que se va» (batería del Kind, 30 nov 2026), una fila más en P1, P3 y P5.
"""

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from src.config.rechazos_del_enlace_de_recuperacion import RechazosDelEnlaceEnMemoria
from src.modules.user.application.dto.user_dto import (
    ResetPasswordRequestDTO,
    UpdateSecurityRequestDTO,
)
from src.modules.user.application.use_cases.reset_password_use_case import ResetPasswordUseCase
from src.modules.user.application.use_cases.update_security_use_case import UpdateSecurityUseCase
from src.modules.user.domain.entities.password_history import PasswordHistory
from src.modules.user.domain.entities.user import User
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.infrastructure.security.security_audit_logger import SecurityAuditLogger
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.asyncio

CLAVE = "V@l1dP@ss123!"
NUEVA = "N3w$ecureP@ss99"
HACE_DOS_ANOS = timedelta(days=730)


async def _cuenta(uow: InMemoryUnitOfWork, email: str) -> User:
    user = User.create(first_name="Ana", last_name="Lopez", email_str=email, plain_password=CLAVE)
    async with uow:
        await uow.users.save(user)
        await uow.commit()
    return user


async def _historial(uow, user: User, cuantas: int, hace: timedelta) -> None:
    """`cuantas` entradas de esa cuenta, de hace `hace`, un minuto entre cada una."""
    ahora = ahora_utc_sin_zona()
    async with uow:
        for i in range(cuantas):
            await uow.password_history.save(
                PasswordHistory(
                    id=None,
                    user_id=user.id,
                    password_hash=f"hash-{hace.days}-{i}",
                    created_at=ahora - hace - timedelta(minutes=i),
                )
            )
        await uow.commit()


async def _de(uow, user: User) -> list[PasswordHistory]:
    async with uow:
        return await uow.password_history.find_recent_by_user(user.id, limit=100)


async def _cambia(uow, user: User) -> None:
    await UpdateSecurityUseCase(uow, security_audit=SecurityAuditLogger()).execute(
        str(user.id.value),
        UpdateSecurityRequestDTO(
            current_password=CLAVE, new_password=NUEVA, confirm_password=NUEVA
        ),
    )


async def test_p1_se_borran_las_de_mas_de_un_ano():
    uow = InMemoryUnitOfWork()
    user = await _cuenta(uow, "p1@example.com")
    await _historial(uow, user, 4, timedelta(days=1))
    await _historial(uow, user, 3, HACE_DOS_ANOS)

    await _cambia(uow, user)

    quedan = await _de(uow, user)
    assert len(quedan) == 6
    assert all(h.created_at > ahora_utc_sin_zona() - timedelta(days=365) for h in quedan)


async def test_p2_las_5_mas_recientes_se_quedan_aunque_sean_viejas():
    uow = InMemoryUnitOfWork()
    user = await _cuenta(uow, "p2@example.com")
    await _historial(uow, user, 6, HACE_DOS_ANOS)

    await _cambia(uow, user)

    quedan = await _de(uow, user)
    assert len(quedan) == 5
    # La más vieja de las 6 (i = 5) es la que se va
    assert "hash-730-5" not in {h.password_hash for h in quedan}


async def test_p3_sin_nada_viejo_no_se_borra_nada():
    uow = InMemoryUnitOfWork()
    user = await _cuenta(uow, "p3@example.com")
    await _historial(uow, user, 2, timedelta(days=1))

    await _cambia(uow, user)

    assert len(await _de(uow, user)) == 4


async def test_p4_no_toca_el_historial_de_otra_cuenta():
    uow = InMemoryUnitOfWork()
    user = await _cuenta(uow, "p4@example.com")
    otra = await _cuenta(uow, "otra@example.com")
    await _historial(uow, otra, 6, HACE_DOS_ANOS)

    await _cambia(uow, user)

    assert len(await _de(uow, otra)) == 6


async def test_p5_restablecer_tambien_purga():
    uow = InMemoryUnitOfWork()
    user = await _cuenta(uow, "p5@example.com")
    await _historial(uow, user, 4, timedelta(days=1))
    await _historial(uow, user, 3, HACE_DOS_ANOS)
    token = user.generate_password_reset_token()
    async with uow:
        await uow.users.save(user)
        await uow.commit()

    await ResetPasswordUseCase(
        uow,
        AsyncMock(),
        security_audit=SecurityAuditLogger(),
        rechazos=RechazosDelEnlaceEnMemoria(),
    ).execute(ResetPasswordRequestDTO(token=token, new_password=NUEVA))

    quedan = await _de(uow, user)
    assert len(quedan) == 6
    assert all(h.created_at > ahora_utc_sin_zona() - timedelta(days=365) for h in quedan)
