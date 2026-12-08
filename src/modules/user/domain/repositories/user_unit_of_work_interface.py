"""
User Unit of Work Interface - User Module Domain Layer

Define el contrato específico para el Unit of Work del módulo de usuarios.
Esta interfaz extiende la base añadiendo acceso al repositorio de usuarios.
"""

from abc import abstractmethod

from src.shared.domain.repositories.unit_of_work_interface import UnitOfWorkInterface

from ..repositories.password_history_repository_interface import (
    PasswordHistoryRepositoryInterface,
)
from ..repositories.push_outbox_repository_interface import (
    PushOutboxRepositoryInterface,
)
from ..repositories.push_token_repository_interface import (
    PushTokenRepositoryInterface,
)
from ..repositories.refresh_token_repository_interface import (
    RefreshTokenRepositoryInterface,
)
from ..repositories.revocacion_pendiente_repository_interface import (
    RevocacionPendienteRepositoryInterface,
)
from ..repositories.terms_acceptance_repository_interface import (
    TermsAcceptanceRepositoryInterface,
)
from ..repositories.user_avatar_upload_repository_interface import (
    UserAvatarUploadRepositoryInterface,
)
from ..repositories.user_device_repository_interface import (
    UserDeviceRepositoryInterface,
)
from ..repositories.user_oauth_account_repository_interface import (
    UserOAuthAccountRepositoryInterface,
)
from ..repositories.user_repository_interface import UserRepositoryInterface


class UserUnitOfWorkInterface(UnitOfWorkInterface):
    """
    Interfaz específica para el Unit of Work del módulo de usuarios.

    Proporciona acceso coordinated a todos los repositorios relacionados
    con el dominio de usuarios, manteniendo consistencia transaccional.

    Repositorios incluidos (v1.13.0, v3.0.0):
    - users: UserRepositoryInterface
    - refresh_tokens: RefreshTokenRepositoryInterface (Session Timeout)
    - password_history: PasswordHistoryRepositoryInterface (Password History)
    - user_devices: UserDeviceRepositoryInterface (Device Fingerprinting)
    - oauth_accounts: UserOAuthAccountRepositoryInterface (Google OAuth)

    Uso típico en casos de uso:
    ```python
    async def register_user(self, command: RegisterUserCommand) -> UserResponse:
        async with self._uow:
            # Verificar que el email no existe
            if await self._uow.users.exists_by_email(command.email):
                raise UserAlreadyExistsError("Email already registered")

            # Crear y guardar usuario
            user = User.create(...)
            await self._uow.users.save(user)

            # Commit automático al salir del contexto

        return UserResponse.from_user(user)
    ```
    """

    @property
    @abstractmethod
    def users(self) -> UserRepositoryInterface:
        """
        Acceso al repositorio de usuarios dentro de la transacción.

        Proporciona una instancia del repositorio de usuarios que participa
        en la misma transacción que otros repositorios del Unit of Work.

        Returns:
            UserRepositoryInterface: Repositorio de usuarios transaccional
        """
        pass

    @property
    @abstractmethod
    def refresh_tokens(self) -> RefreshTokenRepositoryInterface:
        """
        Acceso al repositorio de refresh tokens dentro de la transacción.

        Proporciona una instancia del repositorio de refresh tokens que participa
        en la misma transacción que otros repositorios del Unit of Work.

        Session Timeout (v1.8.0):
        - Permite crear refresh tokens en login
        - Permite validar y revocar tokens en logout
        - Mantiene consistencia transaccional con users

        Returns:
            RefreshTokenRepositoryInterface: Repositorio de refresh tokens transaccional
        """
        pass

    @property
    @abstractmethod
    def password_history(self) -> PasswordHistoryRepositoryInterface:
        """
        Acceso al repositorio de historial de contraseñas dentro de la transacción.

        Proporciona una instancia del repositorio de password history que participa
        en la misma transacción que otros repositorios del Unit of Work.

        Password History (v1.13.0):
        - Permite guardar hashes de contraseñas al cambiar
        - Permite consultar últimas 5 contraseñas para validación
        - Mantiene consistencia transaccional con users

        Returns:
            PasswordHistoryRepositoryInterface: Repositorio de password history transaccional
        """
        pass

    @property
    @abstractmethod
    def user_devices(self) -> UserDeviceRepositoryInterface:
        """
        Acceso al repositorio de dispositivos de usuario dentro de la transacción.

        Proporciona una instancia del repositorio de user devices que participa
        en la misma transacción que otros repositorios del Unit of Work.

        Device Fingerprinting (v1.13.0):
        - Permite registrar/actualizar dispositivos en login/refresh
        - Permite listar dispositivos activos del usuario
        - Permite revocar dispositivos sospechosos
        - Mantiene consistencia transaccional con users

        Returns:
            UserDeviceRepositoryInterface: Repositorio de user devices transaccional
        """
        pass

    @property
    @abstractmethod
    def terms_acceptances(self) -> TermsAcceptanceRepositoryInterface:
        """
        Historial de aceptaciones de los Términos, en la misma transacción.

        Cada aceptación real añade una fila junto al cambio del usuario, así que
        las dos cosas se confirman o se deshacen juntas.
        """
        pass

    @property
    @abstractmethod
    def oauth_accounts(self) -> UserOAuthAccountRepositoryInterface:
        """
        Acceso al repositorio de cuentas OAuth dentro de la transacción.

        Google OAuth (Sprint 3):
        - Permite vincular/desvincular cuentas OAuth
        - Permite buscar por proveedor + ID del proveedor
        - Mantiene consistencia transaccional con users

        Returns:
            UserOAuthAccountRepositoryInterface: Repositorio de OAuth accounts transaccional
        """
        pass

    @property
    @abstractmethod
    def apple_revocations(self) -> RevocacionPendienteRepositoryInterface:
        """
        La cola de refresh tokens de Apple por revocar, en la misma transacción (ADR-060).

        Encolar al desvincular o al borrar, junto al cambio de la cuenta, hace que un fallo
        de Apple después no pierda la revocación.
        """
        pass

    @property
    @abstractmethod
    def avatar_uploads(self) -> UserAvatarUploadRepositoryInterface:
        """
        Acceso al repositorio de fotos de avatar subidas dentro de la transacción.

        Avatar (v2.3.0):
        - Permite guardar/listar/borrar fotos subidas por el usuario (historial acotado a 5)
        - Mantiene consistencia transaccional con users

        Returns:
            UserAvatarUploadRepositoryInterface: Repositorio de avatar uploads transaccional
        """
        pass

    @property
    @abstractmethod
    def push_tokens(self) -> PushTokenRepositoryInterface:
        """
        Los tokens de avisos de los dispositivos, en la misma transacción (ADR-063).

        Cerrar sesión, revocar un dispositivo o cerrar todas las sesiones quitan el
        token en la misma transacción que el cierre: no queda un teléfono recibiendo
        avisos de una sesión que ya no existe.
        """
        pass

    @property
    @abstractmethod
    def push_outbox(self) -> PushOutboxRepositoryInterface:
        """
        La cola de avisos al móvil (ADR-063): la reclama, devuelve y purga la tarea de
        envío. Los casos de uso de otros módulos encolan con el buzón (`IBuzonDeAvisos`)
        sobre la sesión de su propia unidad de trabajo.
        """
        pass
