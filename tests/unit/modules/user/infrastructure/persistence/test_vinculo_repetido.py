"""
Un vínculo que choca al guardarse con otro hecho a la vez (ADR-060): el repositorio
traduce la restricción que salta al error del dominio, para que el caso de uso responda
lo que toca (y no un 500). Cualquier otra violación sube tal cual.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.errors.user_errors import (
    IdentidadYaVinculadaError,
    ProveedorYaVinculadoError,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.sqlalchemy.user_oauth_account_repository import (
    SQLAlchemyUserOAuthAccountRepository,
)

pytestmark = pytest.mark.asyncio


class _ViolacionDelDriverError(Exception):
    """Como la de asyncpg: con el nombre de la restricción."""

    def __init__(self, restriccion: str | None):
        super().__init__("duplicate key value violates unique constraint")
        self.constraint_name = restriccion


def _choque(restriccion: str | None, *, en_el_mensaje: bool = False) -> IntegrityError:
    if en_el_mensaje:
        return IntegrityError(
            "INSERT", {}, Exception(f'violates unique constraint "{restriccion}"')
        )
    orig = Exception("wrapped")
    orig.__cause__ = _ViolacionDelDriverError(restriccion)
    return IntegrityError("INSERT", {}, orig)


async def _guarda_con(error: IntegrityError) -> None:
    sesion = MagicMock()
    sesion.flush = AsyncMock(side_effect=error)
    vinculo = UserOAuthAccount.create(
        UserId.generate(), OAuthProvider.APPLE, "a-1", "ana@example.com"
    )
    await SQLAlchemyUserOAuthAccountRepository(sesion).save(vinculo)


@pytest.mark.parametrize("en_el_mensaje", [False, True])
@pytest.mark.parametrize(
    ("restriccion", "esperado"),
    [
        ("uq_oauth_provider_user", IdentidadYaVinculadaError),
        ("uq_user_provider", ProveedorYaVinculadoError),
    ],
)
async def test_save_unique_violation_becomes_the_domain_error(restriccion, esperado, en_el_mensaje):
    """
    Given: El guardado choca con una restricción única de los vínculos
    When: Se guarda
    Then: El error del dominio de esa restricción (por el driver o por el mensaje)
    """
    with pytest.raises(esperado):
        await _guarda_con(_choque(restriccion, en_el_mensaje=en_el_mensaje))


async def test_save_other_violation_is_raised_as_is():
    """
    Given: Otra violación (una clave ajena, por ejemplo)
    When: Se guarda
    Then: Sube el IntegrityError tal cual
    """
    with pytest.raises(IntegrityError):
        await _guarda_con(_choque("fk_user_oauth_accounts_user_id"))


async def test_find_by_id_for_update_locks_and_rereads_the_row():
    """
    Given: El repositorio de vínculos de SQLAlchemy
    When: Se pide un vínculo para actualizarlo
    Then: SELECT ... FOR UPDATE de esa fila, y la relee aunque ya esté en la sesión
    """
    from sqlalchemy.dialects import postgresql

    from src.config.mappers import start_all_mappers
    from src.modules.user.domain.value_objects.oauth_account_id import OAuthAccountId

    start_all_mappers()
    sesion = MagicMock()
    sesion.execute = AsyncMock(return_value=MagicMock())

    await SQLAlchemyUserOAuthAccountRepository(sesion).find_by_id_for_update(
        OAuthAccountId.generate()
    )

    consulta = sesion.execute.await_args.args[0]
    assert "FOR UPDATE" in str(consulta.compile(dialect=postgresql.dialect()))
    assert consulta.get_execution_options().get("populate_existing") is True
