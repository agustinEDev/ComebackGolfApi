from src.modules.user.domain.repositories.password_history_repository_interface import (
    PasswordHistoryRepositoryInterface,
)
from src.modules.user.domain.repositories.push_outbox_repository_interface import (
    PushOutboxRepositoryInterface,
)
from src.modules.user.domain.repositories.push_token_repository_interface import (
    PushTokenRepositoryInterface,
)
from src.modules.user.domain.repositories.refresh_token_repository_interface import (
    RefreshTokenRepositoryInterface,
)
from src.modules.user.domain.repositories.revocacion_pendiente_repository_interface import (
    RevocacionPendienteRepositoryInterface,
)
from src.modules.user.domain.repositories.terms_acceptance_repository_interface import (
    TermsAcceptanceRepositoryInterface,
)
from src.modules.user.domain.repositories.user_avatar_upload_repository_interface import (
    UserAvatarUploadRepositoryInterface,
)
from src.modules.user.domain.repositories.user_device_repository_interface import (
    UserDeviceRepositoryInterface,
)
from src.modules.user.domain.repositories.user_oauth_account_repository_interface import (
    UserOAuthAccountRepositoryInterface,
)
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_password_history_repository import (
    InMemoryPasswordHistoryRepository,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_push_outbox_repository import (
    InMemoryPushOutboxRepository,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_push_token_repository import (
    InMemoryPushTokenRepository,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_refresh_token_repository import (
    InMemoryRefreshTokenRepository,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_revocacion_pendiente_repository import (
    InMemoryRevocacionPendienteRepository,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_terms_acceptance_repository import (
    InMemoryTermsAcceptanceRepository,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_user_avatar_upload_repository import (
    InMemoryUserAvatarUploadRepository,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_user_device_repository import (
    InMemoryUserDeviceRepository,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_user_oauth_account_repository import (
    InMemoryUserOAuthAccountRepository,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_user_repository import (
    InMemoryUserRepository,
)


class InMemoryUnitOfWork(UserUnitOfWorkInterface):
    """
    Implementación en memoria de la Unit of Work para testing.
    """

    def __init__(self):
        self._users = InMemoryUserRepository()
        self._refresh_tokens = InMemoryRefreshTokenRepository()
        self._password_history = InMemoryPasswordHistoryRepository()
        self._user_devices = InMemoryUserDeviceRepository()
        self._oauth_accounts = InMemoryUserOAuthAccountRepository()
        self._avatar_uploads = InMemoryUserAvatarUploadRepository()
        self._terms_acceptances = InMemoryTermsAcceptanceRepository()
        self._apple_revocations = InMemoryRevocacionPendienteRepository()
        self._push_tokens = InMemoryPushTokenRepository(self._user_devices)
        self._push_outbox = InMemoryPushOutboxRepository()
        self.committed = False

    @property
    def users(self) -> UserRepositoryInterface:
        """Propiedad para acceder al repositorio de usuarios."""
        return self._users

    @property
    def push_tokens(self) -> PushTokenRepositoryInterface:
        """Los tokens de avisos de los dispositivos (ADR-063)."""
        return self._push_tokens

    @property
    def push_outbox(self) -> PushOutboxRepositoryInterface:
        """La cola de avisos al móvil (ADR-063)."""
        return self._push_outbox

    @property
    def refresh_tokens(self) -> RefreshTokenRepositoryInterface:
        """Propiedad para acceder al repositorio de refresh tokens."""
        return self._refresh_tokens

    @property
    def password_history(self) -> PasswordHistoryRepositoryInterface:
        """Propiedad para acceder al repositorio de password history."""
        return self._password_history

    @property
    def user_devices(self) -> UserDeviceRepositoryInterface:
        """Propiedad para acceder al repositorio de user devices."""
        return self._user_devices

    @property
    def oauth_accounts(self) -> UserOAuthAccountRepositoryInterface:
        """Propiedad para acceder al repositorio de OAuth accounts."""
        return self._oauth_accounts

    @property
    def avatar_uploads(self) -> UserAvatarUploadRepositoryInterface:
        """Propiedad para acceder al repositorio de fotos de avatar subidas."""
        return self._avatar_uploads

    @property
    def terms_acceptances(self) -> TermsAcceptanceRepositoryInterface:
        """Propiedad para acceder al historial de aceptaciones de los Términos."""
        return self._terms_acceptances

    @property
    def apple_revocations(self) -> RevocacionPendienteRepositoryInterface:
        """La cola de revocaciones de Apple (ADR-060)."""
        return self._apple_revocations

    async def __aenter__(self):
        self.committed = False
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """
        Finaliza el contexto async - maneja commit/rollback automáticamente.

        Comportamiento:
        - Si NO hubo excepción → commit() automático
        - Si hubo excepción → rollback() automático

        Args:
            exc_type: Tipo de excepción (None si no hubo error)
            exc_val: Valor de la excepción
            exc_tb: Traceback de la excepción
        """
        if exc_type:
            # Si hubo excepción, hacer rollback
            await self.rollback()
        else:
            # Si todo fue exitoso, hacer commit automáticamente
            try:
                await self.commit()
            except Exception:
                # Si commit falla, hacer rollback
                await self.rollback()
                raise

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        self.committed = False

    async def flush(self) -> None:
        """En memoria, flush no tiene un efecto real."""
        pass

    def is_active(self) -> bool:
        """En memoria, la transacción siempre se considera activa."""
        return True
