"""Los tokens de avisos en Postgres (ADR-063)."""

from datetime import datetime

from sqlalchemy import delete, func, or_, select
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
    ) -> None:
        tabla = push_tokens_table
        # Dos guardados del MISMO token a la vez (dos cuentas en el mismo teléfono, casi a
        # la vez) chocarían en el índice único con un 500. Un candado de la transacción por
        # el token los pone en fila: el segundo espera, quita la fila del primero y deja
        # la suya. Una colisión de `hashtext` solo hace esperar a uno ajeno, nunca falla
        await self._session.execute(select(func.pg_advisory_xact_lock(func.hashtext(token.value))))
        # Primero fuera de cualquier OTRO dispositivo que lo tuviera (único): el teléfono
        # ha cambiado de cuenta, o la app se reinstaló con otra sesión
        await self._session.execute(
            delete(tabla)
            .where(tabla.c.token == token.value, tabla.c.device_id != device_id)
            .execution_options(synchronize_session=False)
        )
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
                },
            )
        )

    async def find_by_device(self, device_id: UserDeviceId) -> PushToken | None:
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
        return PushToken(
            platform=PushPlatform(fila.platform),
            value=fila.token,
            apns_environment=ApnsEnvironment(fila.apns_environment)
            if fila.apns_environment
            else None,
        )

    async def delete_for_device(self, device_id: UserDeviceId) -> int:
        resultado = await self._session.execute(
            delete(push_tokens_table)
            .where(push_tokens_table.c.device_id == device_id)
            .execution_options(synchronize_session=False)
        )
        return filas_afectadas(resultado) or 0

    async def delete_for_devices_without_session(self, last_used_before: datetime) -> int:
        dispositivos = user_devices_table.c
        sin_sesion = select(dispositivos.id).where(
            or_(dispositivos.is_active.is_(False), dispositivos.last_used_at < last_used_before)
        )
        resultado = await self._session.execute(
            delete(push_tokens_table)
            .where(push_tokens_table.c.device_id.in_(sin_sesion))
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
