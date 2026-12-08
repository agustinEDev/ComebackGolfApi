from collections.abc import Collection

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import AliasAlreadyTakenError
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.email import Email
from src.modules.user.domain.value_objects.token_hash import hash_del_enlace
from src.modules.user.domain.value_objects.user_id import UserId


class InMemoryUserRepository(UserRepositoryInterface):
    """
    Implementación en memoria del repositorio de usuarios para testing.
    """

    def __init__(self):
        self._users: dict[UserId, User] = {}

    async def save(self, user: User) -> None:
        self._guard_alias_is_free(user)
        self._users[user.id] = user

    async def find_by_id(self, user_id: UserId) -> User | None:
        return self._users.get(user_id)

    async def lock_for_sessions(self, user_id: UserId) -> None:
        # En memoria no hay concurrencia real de transacciones que bloquear.
        return None

    async def lock_for_pairing(self, user_ids: Collection[UserId]) -> set[UserId]:
        # Sin bloqueos en memoria: las que existen, activas y sin anonimizar, como el real
        return {
            uid
            for uid in user_ids
            if (user := self._users.get(uid)) is not None
            and user.is_active
            and not user.is_anonymized
        }

    async def lock_active(self, user_id: UserId) -> bool:
        return user_id in await self.lock_for_pairing([user_id])

    async def find_by_id_for_update(self, user_id: UserId) -> User | None:
        # En memoria no hay concurrencia real de transacciones que bloquear.
        return self._users.get(user_id)

    async def find_by_ids(self, user_ids: list[UserId]) -> list[User]:
        return [self._users[uid] for uid in user_ids if uid in self._users]

    async def find_by_email(self, email: Email) -> User | None:
        for user in self._users.values():
            if user.email == email:
                return user
        return None

    async def find_by_emails(self, emails: Collection[Email]) -> list[User]:
        buscados = set(emails)
        return [u for u in self._users.values() if u.email in buscados]

    async def find_by_alias(self, alias: str) -> User | None:
        normalized = alias.strip().lower()
        if not normalized:
            return None
        for user in self._users.values():
            if user.alias and user.alias.lower() == normalized:
                return user
        return None

    def _guard_alias_is_free(self, user: User) -> None:
        """
        Impone la misma unicidad que el índice de la base de datos.

        Sin esto, un caso de uso podría guardar dos veces el mismo alias en los
        tests unitarios y pasar, contradiciendo lo que hace el repositorio real
        en producción.
        """
        if not user.alias:
            return
        alias_lower = user.alias.lower()
        for other in self._users.values():
            if other.id != user.id and other.alias and other.alias.lower() == alias_lower:
                raise AliasAlreadyTakenError(f"El alias '{user.alias}' ya está en uso.")

    def _matches_search(self, user: User, search: str | None) -> bool:
        if not search or not search.strip():
            return True
        q = search.strip().lower()
        full_name = f"{user.first_name} {user.last_name}".lower()
        email = str(user.email).lower() if user.email else ""
        alias = user.alias.lower() if user.alias else ""
        return (
            q in user.first_name.lower()
            or q in user.last_name.lower()
            or q in full_name
            or q in email
            or (bool(alias) and q in alias)
        )

    def _matches_filters(
        self,
        user: User,
        search: str | None,
        is_admin: bool | None,
        is_active: bool | None,
        email_verified: bool | None,
    ) -> bool:
        if not self._matches_search(user, search):
            return False
        if is_admin is not None and user.is_admin != is_admin:
            return False
        if is_active is not None and user.is_active != is_active:
            return False
        return email_verified is None or user.email_verified == email_verified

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
            limit: Número máximo de usuarios a retornar
            offset: Número de usuarios a saltar
            search: Filtro opcional por nombre/apellidos/email
            is_admin: Filtro opcional por rol
            is_active: Filtro opcional por cuentas activas/desactivadas
            email_verified: Filtro opcional por verificación de email

        Returns:
            Lista de usuarios paginada
        """
        matching = [
            u
            for u in self._users.values()
            if self._matches_filters(u, search, is_admin, is_active, email_verified)
        ]
        matching.sort(key=lambda u: (u.created_at, str(u.id)), reverse=True)
        return matching[offset : offset + limit]

    async def delete_by_id(self, user_id: UserId) -> bool:
        if user_id in self._users:
            del self._users[user_id]
            return True
        return False

    async def update(self, user: User) -> None:
        if user.id in self._users:
            self._guard_alias_is_free(user)
            self._users[user.id] = user

    async def find_by_full_name(self, full_name: str) -> User | None:
        """La cuenta ACTIVA con ese nombre completo, como el repositorio real (F7).

        Con dos o más que se llamen igual, None, como el real (S-16).
        """

        def _normaliza(texto: str) -> str:
            # Sin mayúsculas ni espacios repetidos, a los dos lados (CodeRabbit)
            return " ".join(texto.lower().split())

        buscado = _normaliza(full_name)
        coinciden = [
            user
            for user in self._users.values()
            # Solo activas, como el repositorio real (F7)
            if user.is_active and _normaliza(f"{user.first_name} {user.last_name}") == buscado
        ]
        return coinciden[0] if len(coinciden) == 1 else None

    MIN_SEARCH_LENGTH = 2

    async def search_by_partial_name(
        self,
        query: str,
        limit: int = 10,
        exclude_user_id: UserId | None = None,
        exclude_user_ids: Collection[UserId] = (),
    ) -> list[User]:
        """
        Searches active users by partial name or alias match.

        Requires at least 2 characters. Excluye las cuentas desactivadas, igual
        que el repositorio real, y busca en el alias por la misma razon.
        """
        query_lower = query.lower().strip()
        if len(query_lower) < self.MIN_SEARCH_LENGTH:
            return []
        results = []
        for user in self._users.values():
            if not user.is_active or user.id == exclude_user_id or user.id in exclude_user_ids:
                continue
            full_name = f"{user.first_name} {user.last_name}".lower()
            alias = user.alias.lower() if user.alias else ""
            if (
                query_lower in full_name
                or query_lower in user.first_name.lower()
                or query_lower in user.last_name.lower()
                or (bool(alias) and query_lower in alias)
            ):
                results.append(user)
        # En el mismo orden que el repositorio real
        results.sort(key=lambda u: (u.last_name, u.first_name, str(u.id)))
        return results[:limit]

    async def exists_by_email(self, email: Email) -> bool:
        return any(user.email == email for user in self._users.values())

    async def count_all(
        self,
        search: str | None = None,
        is_admin: bool | None = None,
        is_active: bool | None = None,
        email_verified: bool | None = None,
    ) -> int:
        return len(
            [
                u
                for u in self._users.values()
                if self._matches_filters(u, search, is_admin, is_active, email_verified)
            ]
        )

    async def find_by_verification_token(self, token: str) -> User | None:
        """Busca un usuario por su token de verificación, por su SHA-256 (fase 3, C3)."""
        token_hash = hash_del_enlace(token) if token else None
        for user in self._users.values():
            if token_hash is not None and user.verification_token == token_hash:
                return user
        return None

    async def find_by_password_reset_token(self, token: str) -> User | None:
        """Busca un usuario por su token de reseteo, por su SHA-256 (fase 3, C3).

        Como el de Postgres, es la ÚNICA comprobación del token: igualdad EXACTA del
        SHA-256, nunca prefijos ni sin distinguir mayúsculas; la caducidad es del dominio.
        """
        token_hash = hash_del_enlace(token) if token else None
        for user in self._users.values():
            if token_hash is not None and user.password_reset_token == token_hash:
                return user
        return None

    async def find_ids_with_apple_deletion_pending(
        self, limit: int, after: UserId | None = None
    ) -> list[UserId]:
        """Una página de las cuentas con el borrado de Apple pendiente, por id (ADR-062)."""
        pendientes = sorted(
            (u.id for u in self._users.values() if u.apple_deletion_requested_at is not None),
            key=lambda user_id: str(user_id.value),
        )
        if after is not None:
            pendientes = [i for i in pendientes if str(i.value) > str(after.value)]
        return pendientes[:limit]
