"""
SQLAlchemy User OAuth Account Repository.

Implementación del repositorio de OAuth accounts usando SQLAlchemy (async).
"""

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.errors.user_errors import (
    IdentidadYaVinculadaError,
    ProveedorYaVinculadoError,
)
from src.modules.user.domain.repositories.user_oauth_account_repository_interface import (
    UserOAuthAccountRepositoryInterface,
)
from src.modules.user.domain.value_objects.oauth_account_id import OAuthAccountId
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.sqlalchemy.user_oauth_account_mapper import (
    user_oauth_accounts_table,
)

# Las restricciones únicas de user_oauth_accounts (user_oauth_account_mapper.py y la
# migración e5a7b9c3d1f4)
RESTRICCION_DE_LA_IDENTIDAD = "uq_oauth_provider_user"
RESTRICCION_DEL_PROVEEDOR = "uq_user_provider"


def nombre_de_la_restriccion(error: IntegrityError) -> str | None:
    """
    La restricción que saltó: la que dice el driver (asyncpg la pone en la causa) o, si
    no la dice, la que aparezca en el mensaje.
    """
    causa = getattr(error.orig, "__cause__", None)
    nombre = getattr(causa, "constraint_name", None) or getattr(error.orig, "constraint_name", None)
    if nombre:
        return str(nombre)
    texto = str(error.orig)
    for restriccion in (RESTRICCION_DE_LA_IDENTIDAD, RESTRICCION_DEL_PROVEEDOR):
        if restriccion in texto:
            return restriccion
    return None


class SQLAlchemyUserOAuthAccountRepository(UserOAuthAccountRepositoryInterface):
    """Implementación SQLAlchemy del repositorio de OAuth accounts."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def save(self, oauth_account: UserOAuthAccount) -> None:
        self._session.add(oauth_account)
        try:
            await self._session.flush()
        except IntegrityError as error:
            # Otra petición vinculó a la vez: el error del dominio, por la restricción
            # (ADR-060). Cualquier otra violación sube tal cual
            restriccion = nombre_de_la_restriccion(error)
            if restriccion == RESTRICCION_DE_LA_IDENTIDAD:
                raise IdentidadYaVinculadaError("Identity linked concurrently") from error
            if restriccion == RESTRICCION_DEL_PROVEEDOR:
                raise ProveedorYaVinculadoError("Provider linked concurrently") from error
            raise

    async def find_by_provider_and_provider_user_id(
        self, provider: OAuthProvider, provider_user_id: str
    ) -> UserOAuthAccount | None:
        stmt = (
            select(UserOAuthAccount)
            .where(user_oauth_accounts_table.c.provider == provider.value)
            .where(user_oauth_accounts_table.c.provider_user_id == provider_user_id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().first()

    async def find_by_user_id(self, user_id: UserId) -> list[UserOAuthAccount]:
        stmt = select(UserOAuthAccount).where(
            user_oauth_accounts_table.c.user_id == str(user_id.value)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def find_by_user_id_and_provider(
        self, user_id: UserId, provider: OAuthProvider
    ) -> UserOAuthAccount | None:
        stmt = (
            select(UserOAuthAccount)
            .where(user_oauth_accounts_table.c.user_id == str(user_id.value))
            .where(user_oauth_accounts_table.c.provider == provider.value)
        )
        result = await self._session.execute(stmt)
        return result.scalars().first()

    async def find_by_id_for_update(
        self, oauth_account_id: OAuthAccountId
    ) -> UserOAuthAccount | None:
        stmt = (
            select(UserOAuthAccount)
            .where(user_oauth_accounts_table.c.id == str(oauth_account_id.value))
            .with_for_update()
            # La fila actual, no la copia que la sesión ya tuviera de antes del bloqueo
            .execution_options(populate_existing=True)
        )
        result = await self._session.execute(stmt)
        return result.scalars().first()

    async def delete(self, oauth_account: UserOAuthAccount) -> None:
        stmt = delete(user_oauth_accounts_table).where(
            user_oauth_accounts_table.c.id == str(oauth_account.id.value)
        )
        await self._session.execute(stmt)
        await self._session.flush()
