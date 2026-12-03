"""
User OAuth Account Mapper - Infrastructure Layer

Mapeo imperativo entre la entidad UserOAuthAccount y la tabla user_oauth_accounts.
"""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    String,
    Table,
    Text,
    UniqueConstraint,
    inspect,
)
from sqlalchemy.exc import NoInspectionAvailable
from sqlalchemy.types import TypeDecorator

from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.oauth_account_id import OAuthAccountId
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.infrastructure.persistence.sqlalchemy.base import (
    mapper_registry,
    metadata,
)
from src.shared.infrastructure.persistence.sqlalchemy.tipos_de_id import tipo_de_id

# --- TypeDecorator para OAuthAccountId ---
OAuthAccountIdDecorator = tipo_de_id(OAuthAccountId)


# --- TypeDecorator para UserId ---
UserIdDecorator = tipo_de_id(UserId)


# --- TypeDecorator para OAuthProvider ---
class OAuthProviderDecorator(TypeDecorator):
    """TypeDecorator para OAuthProvider enum como String."""

    impl = String(20)
    cache_ok = True

    def process_bind_param(self, value: OAuthProvider | str | None, dialect) -> str | None:
        if isinstance(value, OAuthProvider):
            return value.value
        if isinstance(value, str):
            return value
        return None

    def process_result_value(self, value: str | None, dialect) -> OAuthProvider | None:
        if value is None:
            return None
        return OAuthProvider(value)


# --- Definición de la Tabla ---
user_oauth_accounts_table = Table(
    "user_oauth_accounts",
    metadata,
    Column("id", OAuthAccountIdDecorator, primary_key=True),
    Column(
        "user_id",
        UserIdDecorator,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("provider", OAuthProviderDecorator, nullable=False),
    Column("provider_user_id", String(255), nullable=False),
    Column("provider_email", String(255), nullable=False),
    Column("created_at", DateTime, nullable=False),
    # Apple (ADR-060): el refresh token cifrado, para revocarlo; con qué client id se
    # canjeó; y si el correo es de reenvío. NULL en las de Google
    Column("refresh_token_cifrado", Text, nullable=True),
    Column("client_id", String(255), nullable=True),
    Column("is_private_email", Boolean, nullable=True),
    # El último token del otro cliente de Apple (web o app de iOS), para revocarlo también
    # (migración f6c2a8d4b1e3)
    Column("otro_refresh_token_cifrado", Text, nullable=True),
    Column("otro_client_id", String(255), nullable=True),
    # Desde cuándo Apple no reenvía su correo de reenvío (aviso email-disabled, ADR-062;
    # migración b8e4f2a6c9d1). NULL: lo reenvía, o no es de Apple
    Column("email_relay_disabled_at", DateTime, nullable=True),
    # La hora del último aviso de reenvío apuntado: uno anterior no cambia nada
    Column("email_relay_event_at", DateTime, nullable=True),
    # Unique constraint: una cuenta de proveedor solo puede vincularse una vez
    UniqueConstraint("provider", "provider_user_id", name="uq_oauth_provider_user"),
    # Unique constraint: un usuario solo puede tener una cuenta por proveedor
    UniqueConstraint("user_id", "provider", name="uq_user_provider"),
    # Index para búsquedas por user_id
    Index("ix_oauth_accounts_user_id", "user_id"),
)


def start_oauth_account_mappers():
    """
    Inicia el mapeo entre UserOAuthAccount y user_oauth_accounts table.
    Idempotente.
    """
    try:
        inspect(UserOAuthAccount)
    except NoInspectionAvailable:
        mapper_registry.map_imperatively(
            UserOAuthAccount,
            user_oauth_accounts_table,
            properties={
                "_id": user_oauth_accounts_table.c.id,
                "_user_id": user_oauth_accounts_table.c.user_id,
                "_provider": user_oauth_accounts_table.c.provider,
                "_provider_user_id": user_oauth_accounts_table.c.provider_user_id,
                "_provider_email": user_oauth_accounts_table.c.provider_email,
                "_created_at": user_oauth_accounts_table.c.created_at,
                "_refresh_token_cifrado": user_oauth_accounts_table.c.refresh_token_cifrado,
                "_client_id": user_oauth_accounts_table.c.client_id,
                "_is_private_email": user_oauth_accounts_table.c.is_private_email,
                "_otro_refresh_token_cifrado": (
                    user_oauth_accounts_table.c.otro_refresh_token_cifrado
                ),
                "_otro_client_id": user_oauth_accounts_table.c.otro_client_id,
                "_email_relay_disabled_at": user_oauth_accounts_table.c.email_relay_disabled_at,
                "_email_relay_event_at": user_oauth_accounts_table.c.email_relay_event_at,
            },
        )
