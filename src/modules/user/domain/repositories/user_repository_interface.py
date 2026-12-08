"""
User Repository Interface - Domain Layer

Define el contrato para la persistencia de usuarios siguiendo principios de Clean Architecture.
Esta interfaz pertenece al dominio y será implementada en la capa de infraestructura.
"""

from abc import ABC, abstractmethod
from collections.abc import Collection

from ..entities.user import User
from ..value_objects.email import Email
from ..value_objects.user_id import UserId


class UserRepositoryInterface(ABC):
    """
    Interfaz para el repositorio de usuarios.

    Define las operaciones básicas CRUD y consultas específicas del dominio de usuarios.
    Esta interfaz es independiente de la implementación de persistencia concreta.

    Principios seguidos:
    - Dependency Inversion: El dominio define el contrato, infraestructura lo implementa
    - Single Responsibility: Solo operaciones relacionadas con persistencia de users
    - Interface Segregation: Métodos específicos y cohesivos
    """

    @abstractmethod
    async def save(self, user: User) -> None:
        """
        Guarda un usuario en el repositorio.

        Args:
            user (User): La entidad usuario a guardar

        Raises:
            UserAlreadyExistsError: Si ya existe un usuario con el mismo email
        """
        pass

    @abstractmethod
    async def find_by_id(self, user_id: UserId) -> User | None:
        """
        Busca un usuario por su ID único.

        Args:
            user_id (UserId): El identificador único del usuario

        Returns:
            Optional[User]: El usuario encontrado o None si no existe
        """
        pass

    @abstractmethod
    async def lock_for_sessions(self, user_id: UserId) -> None:
        """
        Bloqueo compartido de la fila del usuario (FOR KEY SHARE) para abrir, rotar o
        cerrar sus sesiones (F-02). No choca con otros refrescos, pero sí con quien la
        bloquea para cambiar la contraseña: así todos toman los bloqueos en el mismo
        orden (cuenta → dispositivo → tokens) y no hay interbloqueos.
        """

    @abstractmethod
    async def lock_for_pairing(self, user_ids: Collection[UserId]) -> set[UserId]:
        """
        Bloqueo compartido (FOR KEY SHARE) de las filas de esas cuentas, hasta el final de
        la transacción, y cuáles se pueden emparejar: las que existen, ACTIVAS y sin
        anonimizar (1 y 2 dic 2026, ADR-059). Lo toma quien guarda un partido con ellas
        (generar, reasignar): choca con el FOR UPDATE del borrado de una cuenta o de su
        desactivación, así que uno espera al otro. Una desactivada por el administrador o
        anonimizada no vuelve a emparejarse.
        """

    @abstractmethod
    async def lock_active(self, user_id: UserId) -> bool:
        """
        Bloqueo compartido (FOR KEY SHARE) de la fila de la cuenta, hasta el final de la
        transacción, y si se puede usar: existe, está activa y sin anonimizar (2 dic 2026,
        ADR-059). Lo toma quien guarda una fila que la referencia (una inscripción, una
        competición o una partida suya, una invitación a ella), en la misma sesión: choca
        con el FOR UPDATE del borrado, así que nada se cuela tras anonimizarla.
        """

    @abstractmethod
    async def find_by_id_for_update(self, user_id: UserId) -> User | None:
        """
        Busca un usuario por su ID con bloqueo de fila (SELECT ... FOR UPDATE).

        Usar dentro de una transacción cuando la operación es read-modify-write
        y debe serializarse frente a otras transacciones concurrentes sobre el
        mismo usuario (p.ej. podar el historial de avatares subidos).

        Args:
            user_id (UserId): El identificador único del usuario

        Returns:
            Optional[User]: El usuario encontrado (con la fila bloqueada) o None
        """
        pass

    @abstractmethod
    async def find_by_ids(self, user_ids: list[UserId]) -> list[User]:
        """
        Busca múltiples usuarios por sus IDs en una sola consulta.

        Args:
            user_ids (list[UserId]): Lista de identificadores únicos

        Returns:
            list[User]: Lista de usuarios encontrados (puede ser menor que user_ids si algunos no existen)
        """
        pass

    @abstractmethod
    async def find_by_email(self, email: Email) -> User | None:
        """
        Busca un usuario por su dirección de email.

        Args:
            email (Email): La dirección de email del usuario

        Returns:
            Optional[User]: El usuario encontrado o None si no existe
        """
        pass

    @abstractmethod
    async def find_by_emails(self, emails: Collection[Email]) -> list[User]:
        """
        Los usuarios de esas direcciones de email, en una sola consulta (las que no son de
        nadie no salen). El orden no está garantizado.
        """

    @abstractmethod
    async def exists_by_email(self, email: Email) -> bool:
        """
        Verifica si existe un usuario con el email especificado.

        Args:
            email (Email): La dirección de email a verificar

        Returns:
            bool: True si existe, False si no existe
        """
        pass

    @abstractmethod
    async def find_by_alias(self, alias: str) -> User | None:
        """
        Busca un usuario por su alias, ignorando mayúsculas.

        Es la consulta con la que se comprueba si un alias está libre antes de
        guardarlo. No sustituye al índice único de la base de datos: entre esta
        consulta y el commit cabe otra petición pidiendo el mismo alias.

        Args:
            alias (str): El alias a buscar

        Returns:
            Optional[User]: El usuario que lo tiene, o None si está libre
        """
        pass

    @abstractmethod
    async def find_by_full_name(self, full_name: str) -> User | None:
        """
        Busca un usuario ACTIVO por su nombre completo (first_name + last_name).
        Las desactivadas no se encuentran (F7): se descartan en la consulta.

        Args:
            full_name (str): El nombre completo del usuario

        Returns:
            Optional[User]: El usuario encontrado o None si no existe
        """
        pass

    @abstractmethod
    async def search_by_partial_name(
        self,
        query: str,
        limit: int = 10,
        exclude_user_id: UserId | None = None,
        exclude_user_ids: Collection[UserId] = (),
    ) -> list[User]:
        """
        Searches users whose first_name, last_name or alias partially matches the query (case-insensitive).

        Solo devuelve cuentas activas: esta búsqueda está abierta a cualquier
        usuario registrado, así que una cuenta desactivada no puede aparecer en
        ella. Para ver también las desactivadas está el listado de
        administración, que filtra por `is_active` explícitamente.

        Args:
            query (str): Partial name to search for (min 2 characters)
            limit (int): Maximum number of results to return (default: 10)
            exclude_user_id (UserId | None): Quien busca, que no se encuentra a
                sí mismo ni ocupa un hueco del límite (FE #938)

        Returns:
            list[User]: List of matching active users
        """
        pass

    @abstractmethod
    async def update(self, user: User) -> None:
        """
        Actualiza un usuario existente en el repositorio.

        Args:
            user (User): La entidad usuario con los datos actualizados

        Raises:
            UserNotFoundError: Si el usuario no existe
        """
        pass

    @abstractmethod
    async def delete_by_id(self, user_id: UserId) -> bool:
        """
        Elimina un usuario del repositorio por su ID.

        Args:
            user_id (UserId): El identificador único del usuario

        Returns:
            bool: True si se eliminó, False si no existía
        """
        pass

    @abstractmethod
    async def find_all(
        self,
        limit: int = 100,
        offset: int = 0,
        search: str | None = None,
        is_admin: bool | None = None,
        is_active: bool | None = None,
        email_verified: bool | None = None,
    ) -> list[User]:
        """
        Obtiene una lista paginada de usuarios, opcionalmente filtrada.

        Args:
            limit (int): Número máximo de usuarios a retornar (default: 100)
            offset (int): Número de usuarios a saltar (default: 0)
            search (str | None): Si se indica, filtra por coincidencia parcial
                (case-insensitive) en nombre, apellidos, alias o email
            is_admin (bool | None): Si se indica, filtra por rol (admin/jugador)
            is_active (bool | None): Si se indica, filtra por cuentas activas/desactivadas
            email_verified (bool | None): Si se indica, filtra por email verificado o no

        Returns:
            List[User]: Lista de usuarios encontrados
        """
        pass

    @abstractmethod
    async def count_all(
        self,
        search: str | None = None,
        is_admin: bool | None = None,
        is_active: bool | None = None,
        email_verified: bool | None = None,
    ) -> int:
        """
        Cuenta usuarios, opcionalmente filtrados (ver find_all).

        Returns:
            int: Número total de usuarios que coinciden con el filtro
        """
        pass

    @abstractmethod
    async def find_by_verification_token(self, token: str) -> User | None:
        """
        Busca un usuario por su token de verificación de email.

        Se guarda el SHA-256 del token (fase 3): la implementación busca por el hash
        del que llega. Uno guardado en claro antes del cambio no se encuentra.

        Args:
            token (str): El token de verificación, en claro (el del enlace)

        Returns:
            Optional[User]: El usuario encontrado o None si no existe
        """
        pass

    @abstractmethod
    async def find_by_password_reset_token(self, token: str) -> User | None:
        """
        Busca un usuario por su token de reseteo de contraseña.

        Args:
            token (str): El token de reseteo de contraseña (generado con generate_password_reset_token)

        Returns:
            Optional[User]: El usuario encontrado o None si no existe o el token expiró

        Security:
            - Busca por el SHA-256 del token, que es lo que se guarda (fase 3)
            - ÚNICA comprobación del token: igualdad EXACTA de su SHA-256 con el
              guardado; nunca LIKE, prefijos ni sin distinguir mayúsculas. Vacío, casi
              igual o de otra cuenta → None
            - El dominio (User.can_reset_password) solo mira que haya enlace y que no
              haya caducado: recibe el hash guardado de la cuenta encontrada aquí
            - Contrato fijado en test_busca_el_enlace_exacto_* (en memoria y Postgres)
            - Solo busca tokens activos (no nulos)
            - NO mira la caducidad: eso es del dominio
            - Usa índice único ix_users_password_reset_token para búsqueda rápida

        Example:
            >>> user = await repository.find_by_password_reset_token("abc123...")
            >>> if user and user.can_reset_password(user.password_reset_token):
            ...     # Token válido y no expirado
        """
        pass

    @abstractmethod
    async def find_ids_with_apple_deletion_pending(
        self, limit: int, after: UserId | None = None
    ) -> list[UserId]:
        """
        Las cuentas que Apple pidió borrar y esperan a que nada las retenga (ADR-062), por su
        id, las que van detrás de `after`, como mucho `limit`: una página. Quien repasa las
        recorre todas página a página, así ninguna se queda siempre fuera. Sin bloquear:
        quien borra bloquea cada una.
        """
