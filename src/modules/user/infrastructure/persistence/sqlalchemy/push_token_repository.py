"""Los tokens de avisos en Postgres (ADR-063)."""

from datetime import datetime

from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.user.domain.repositories.push_token_repository_interface import (
    PushTokenRepositoryInterface,
)
from src.modules.user.domain.value_objects.push_token import (
    ApnsEnvironment,
    PushPlatform,
    PushToken,
)
from src.modules.user.domain.value_objects.user_device_id import UserDeviceId
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.sqlalchemy.push_token_mapper import (
    push_tokens_table,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.user_device_mapper import (
    user_devices_table,
)
from src.shared.infrastructure.persistence.filas_afectadas import filas_afectadas


class SQLAlchemyPushTokenRepository(PushTokenRepositoryInterface):
    """Sobre la tabla, en la sesión (y la transacción) abierta."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def save_for_device(
        self, device_id: UserDeviceId, token: PushToken, now: datetime
    ) -> list[UserId]:
        tabla = push_tokens_table
        # Dos guardados del MISMO token a la vez (dos cuentas en el mismo teléfono, casi a
        # la vez) chocarían en el índice único con un 500. Un candado de la transacción por
        # el token los pone en fila: el segundo espera, quita la fila del primero y deja la
        # suya. Con prefijo y en 64 bits, como los demás candados del repositorio: no
        # comparte claves con los de los procesos periódicos. Y con tope de espera: mejor
        # un error a los 5 s que una petición colgada
        await self._session.execute(text("SET LOCAL lock_timeout = '5s'"))
        await self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:clave, 0))"),
            {"clave": f"push-token:{token.value}"},
        )
        # Primero fuera de cualquier OTRO dispositivo que lo tuviera (único): el teléfono
        # ha cambiado de cuenta, o la app se reinstaló con otra sesión. Devuelve de quién
        # eran, para el log de seguridad
        dispositivos = user_devices_table.c
        quitados = await self._session.execute(
            delete(tabla)
            .where(
                tabla.c.token == token.value,
                tabla.c.device_id != device_id,
                tabla.c.device_id == dispositivos.id,
            )
            .returning(dispositivos.user_id)
            .execution_options(synchronize_session=False)
        )
        de_quien = list(quitados.scalars().all())
        entorno = token.apns_environment.value if token.apns_environment else None
        alta = insert(tabla).values(
            device_id=device_id,
            platform=token.platform.value,
            token=token.value,
            apns_environment=entorno,
            created_at=now,
            updated_at=now,
        )
        await self._session.execute(
            alta.on_conflict_do_update(
                index_elements=[tabla.c.device_id],
                set_={
                    "platform": alta.excluded.platform,
                    "token": alta.excluded.token,
                    "apns_environment": alta.excluded.apns_environment,
                    "updated_at": alta.excluded.updated_at,
                    # Un token guardado (nuevo o el mismo otra vez) recibe el número
                    "last_badge": None,
                },
            )
        )
        return de_quien

    async def find_by_device(self, device_id: UserDeviceId) -> PushToken | None:
        """El token del dispositivo (lo usará el envío de la parte 2 de ADR-063)."""
        tabla = push_tokens_table.c
        fila = (
            await self._session.execute(
                select(tabla.platform, tabla.token, tabla.apns_environment).where(
                    tabla.device_id == device_id
                )
            )
        ).first()
        if fila is None:
            return None
        return _token_de_la_fila(fila)

    async def find_for_user(self, user_id: UserId) -> list[PushToken]:
        """Los de sus dispositivos activos (los revocados ya no reciben nada)."""
        tabla = push_tokens_table.c
        dispositivos = user_devices_table.c
        filas = (
            await self._session.execute(
                select(tabla.platform, tabla.token, tabla.apns_environment)
                .join(user_devices_table, dispositivos.id == tabla.device_id)
                .where(dispositivos.user_id == user_id, dispositivos.is_active.is_(True))
                .order_by(tabla.device_id)
            )
        ).all()
        return [_token_de_la_fila(fila) for fila in filas]

    async def last_badges(self, user_id: UserId) -> dict[str, int]:
        tabla = push_tokens_table.c
        dispositivos = user_devices_table.c
        filas = await self._session.execute(
            select(tabla.token, tabla.last_badge)
            .join(user_devices_table, dispositivos.id == tabla.device_id)
            .where(
                dispositivos.user_id == user_id,
                dispositivos.is_active.is_(True),
                tabla.last_badge.is_not(None),
            )
        )
        return {str(token): int(numero) for token, numero in filas.all()}

    async def set_last_badge(self, value: str, badge: int) -> None:
        await self._session.execute(
            update(push_tokens_table)
            .where(push_tokens_table.c.token == value)
            .values(last_badge=badge)
            .execution_options(synchronize_session=False)
        )

    async def delete_by_value(self, value: str, invalid_since: datetime | None = None) -> int:
        borrado = delete(push_tokens_table).where(push_tokens_table.c.token == value)
        if invalid_since is not None:
            borrado = borrado.where(push_tokens_table.c.updated_at < invalid_since)
        resultado = await self._session.execute(
            borrado.execution_options(synchronize_session=False)
        )
        return filas_afectadas(resultado) or 0

    async def delete_for_device(self, device_id: UserDeviceId) -> int:
        resultado = await self._session.execute(
            delete(push_tokens_table)
            .where(push_tokens_table.c.device_id == device_id)
            .execution_options(synchronize_session=False)
        )
        return filas_afectadas(resultado) or 0

    async def delete_for_revoked_devices(self) -> int:
        revocados = select(user_devices_table.c.id).where(user_devices_table.c.is_active.is_(False))
        resultado = await self._session.execute(
            delete(push_tokens_table)
            .where(push_tokens_table.c.device_id.in_(revocados))
            .execution_options(synchronize_session=False)
        )
        return filas_afectadas(resultado) or 0

    async def delete_all_for_user(self, user_id: UserId) -> int:
        suyos = select(user_devices_table.c.id).where(user_devices_table.c.user_id == user_id)
        resultado = await self._session.execute(
            delete(push_tokens_table)
            .where(push_tokens_table.c.device_id.in_(suyos))
            .execution_options(synchronize_session=False)
        )
        return filas_afectadas(resultado) or 0


def _token_de_la_fila(fila) -> PushToken:
    return PushToken(
        platform=PushPlatform(fila.platform),
        value=fila.token,
        apns_environment=ApnsEnvironment(fila.apns_environment) if fila.apns_environment else None,
    )
