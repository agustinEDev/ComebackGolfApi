"""
Borrar una cuenta desde el panel de administración (2 dic 2026, ADR-059): la anonimiza,
con la misma regla que el borrado propio.

| Caso | Situación                                  | Resultado                                     |
|------|--------------------------------------------|-----------------------------------------------|
| M1   | nada en juego                              | anonimizada; borradores, purga y auditoría    |
| M2   | en algo que sigue en juego                 | 409 con la lista; nada cambia                 |
| M3   | no existe / ya anonimizada                 | UserNotFoundError sin mirar nada              |
| M4   | lo que la retiene                          | se lee con la fila bloqueada                  |
| M5   | la purga falla                             | el borrado vale igual                         |
"""

import logging
from unittest.mock import AsyncMock, Mock

import pytest

from src.modules.user.application.exceptions import AccountInActiveCompetitionError
from src.modules.user.application.services.anonimiza_la_cuenta import AnonimizaLaCuenta
from src.modules.user.application.use_cases.admin_delete_user_use_case import (
    AdminDeleteUserUseCase,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import UserNotFoundError
from src.modules.user.domain.value_objects.account_blocker import (
    AccountBlocker,
    BlockerRole,
    BlockerType,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)

pytestmark = pytest.mark.asyncio

ADMIN = "admin-id"
EN_JUEGO = [AccountBlocker(BlockerType.COMPETITION, "c-1", "Copa", BlockerRole.ENROLLED)]


class _Escenario:
    def __init__(self, en_juego: list[AccountBlocker] | None = None):
        self.uow = InMemoryUnitOfWork()
        self.actividad = Mock()
        self.actividad.lo_que_la_retiene = AsyncMock(return_value=list(en_juego or []))
        self.actividad.retira_sus_solicitudes = AsyncMock(return_value=0)
        self.borrador = Mock()
        self.borrador.borra_los_de = AsyncMock(return_value={"friendships": 4})
        self.auditoria = Mock()
        self.limpieza = Mock()
        self.limpieza.execute = AsyncMock(return_value=0)
        self.caso = AdminDeleteUserUseCase(
            self.uow,
            AnonimizaLaCuenta(self.actividad, [self.borrador]),
            security_audit=self.auditoria,
            quick_match_purge=self.limpieza,
        )

    async def cuenta(self) -> User:
        user = User.create(
            first_name="Carlos",
            last_name="Ruiz",
            email_str="carlos@test.com",
            plain_password="SecureP@ssw0rd123",
        )
        async with self.uow:
            await self.uow.users.save(user)
        return user

    async def lee(self, user: User) -> User:
        async with self.uow:
            return await self.uow.users.find_by_id(user.id)

    async def borra(self, user_id: str) -> None:
        await self.caso.execute(user_id, actor_user_id=ADMIN, ip_address="203.0.113.9")


async def test_borrar_sin_nada_en_juego_la_anonimiza_y_lo_apunta():
    """
    Given: Una cuenta que no está en nada que siga en juego
    When: El administrador la borra
    Then: Sigue en la tabla, anonimizada e inactiva; sus datos personales se borran, sus
          partidas tiradas se purgan y queda en el log quién la borró
    """
    e = _Escenario()
    user = await e.cuenta()

    await e.borra(str(user.id))

    guardada = await e.lee(user)
    assert guardada.is_anonymized and not guardada.is_active
    assert str(guardada.email) == f"deleted-{user.id.value}@deleted.example"
    e.borrador.borra_los_de.assert_awaited_once_with(user.id)
    e.limpieza.execute.assert_awaited_once_with(str(user.id))
    datos = e.auditoria.log_account_deleted_by_admin.call_args.kwargs
    assert (datos["user_id"], datos["deleted_user_id"]) == (ADMIN, str(user.id))


async def test_borrar_en_algo_que_sigue_en_juego_se_rechaza_con_la_lista():
    """
    Given: Una cuenta inscrita en un torneo sin terminar
    When: El administrador la borra
    Then: AccountInActiveCompetitionError con lo que la retiene (la ruta da 409); la
          cuenta sigue igual, sin borrar nada, sin purga ni log
    """
    e = _Escenario(en_juego=EN_JUEGO)
    user = await e.cuenta()

    with pytest.raises(AccountInActiveCompetitionError) as rechazo:
        await e.borra(str(user.id))

    assert list(rechazo.value.blocking) == EN_JUEGO
    guardada = await e.lee(user)
    assert guardada.is_active and not guardada.is_anonymized
    e.borrador.borra_los_de.assert_not_awaited()
    e.limpieza.execute.assert_not_awaited()
    e.auditoria.log_account_deleted_by_admin.assert_not_called()


@pytest.mark.parametrize("ya_anonimizada", [False, True])
async def test_borrar_una_cuenta_que_no_esta_da_no_encontrada_sin_mirar_nada(ya_anonimizada):
    """
    Given: Un id sin cuenta, o una cuenta ya anonimizada
    When: El administrador la borra
    Then: UserNotFoundError (404), sin mirar lo que la retiene ni borrar nada
    """
    e = _Escenario()
    if ya_anonimizada:
        user = await e.cuenta()
        await e.borra(str(user.id))
        e.actividad.lo_que_la_retiene.reset_mock()
        e.borrador.borra_los_de.reset_mock()
        user_id = str(user.id)
    else:
        user_id = str(UserId.generate())

    with pytest.raises(UserNotFoundError):
        await e.borra(user_id)

    e.actividad.lo_que_la_retiene.assert_not_awaited()
    e.borrador.borra_los_de.assert_not_awaited()


async def test_borrar_lee_lo_que_la_retiene_con_la_fila_bloqueada():
    """
    Given: Una cuenta
    When: El administrador la borra
    Then: Lo que la retiene se lee después de bloquear su fila, en la misma transacción
    """
    e = _Escenario()
    user = await e.cuenta()
    orden: list[str] = []
    bloquea = e.uow.users.find_by_id_for_update

    async def con_bloqueo(user_id):
        orden.append("bloqueo")
        return await bloquea(user_id)

    async def retiene(user_id):
        orden.append("retiene")
        return []

    e.uow.users.find_by_id_for_update = con_bloqueo
    e.actividad.lo_que_la_retiene = AsyncMock(side_effect=retiene)

    await e.borra(str(user.id))

    assert orden == ["bloqueo", "retiene"]


async def test_borrar_con_la_purga_caida_la_borra_igual(caplog):
    """
    Given: La limpieza de partidas rápidas falla
    When: El administrador borra la cuenta
    Then: El borrado vale igual; un ERROR con el tipo del fallo
    """
    e = _Escenario()
    e.limpieza.execute = AsyncMock(side_effect=RuntimeError("caída"))
    user = await e.cuenta()

    with caplog.at_level(logging.ERROR):
        await e.borra(str(user.id))

    assert (await e.lee(user)).is_anonymized
    assert any("RuntimeError" in r.getMessage() for r in caplog.records)
