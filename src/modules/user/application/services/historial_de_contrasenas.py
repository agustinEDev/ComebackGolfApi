"""
Las reglas del historial de contraseñas, en un solo sitio para el cambio de seguridad
y la recuperación (batería del Kind antes de la v2.83.0).

Antes la recuperación no miraba el historial (ADR-029: solo guardaba) y la contraseña
del alta nunca entraba en él, así que en el primer cambio se podía volver a ella.
Decidido el 30 nov 2026: la nueva se compara con la actual y con las recientes, y al
cambiarla, la que se va entra en el historial si no estaba. Así quedan cubiertas las
altas nuevas y quien ya existía, sin migrar datos.
"""

from datetime import timedelta

from src.modules.user.domain.entities.password_history import (
    CONTRASENAS_QUE_NO_SE_REPITEN,
    RETENCION_DEL_HISTORIAL,
    PasswordHistory,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.password import (
    MENSAJES_DE_LA_CONTRASENA,
    CodigoDeContrasena,
    InvalidPasswordError,
    Password,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.application.concurrencia.bcrypt_executor import run_bcrypt
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

# La que se va queda justo antes que la nueva: con la misma hora, el desempate por id
# (aleatorio) podía ponerla delante y dejar fuera de las que se miran a la nueva
_ANTES_DE_LA_NUEVA = timedelta(microseconds=1)


def hashes_que_no_se_repiten(actual: str | None, historial: list[PasswordHistory]) -> list[str]:
    """La actual y las recientes, sin repetir: la actual suele ser la última del
    historial (el mismo hash), y cada bcrypt de más cuesta ~250 ms."""
    hashes = ([actual] if actual else []) + [h.password_hash for h in historial]
    return list(dict.fromkeys(hashes))


def ya_usada() -> InvalidPasswordError:
    """El error de una contraseña ya usada. Con su código (BE #519): el cliente lo
    traduce por él, no por el texto, que va en inglés."""
    return InvalidPasswordError(
        MENSAJES_DE_LA_CONTRASENA[CodigoDeContrasena.REUSED],
        error_code=CodigoDeContrasena.REUSED,
    )


async def rechaza_si_ya_la_uso(nueva: str, hashes: list[str]) -> None:
    """PASSWORD_REUSED si la nueva es una de esas (un bcrypt por hash)."""
    for hash_anterior in hashes:
        if await run_bcrypt(Password(hash_anterior).verify, nueva):
            raise ya_usada()


async def guarda_el_cambio(
    uow: UserUnitOfWorkInterface,
    user_id: UserId,
    saliente: str | None,
    nueva: str,
) -> None:
    """
    Con la fila de la cuenta bloqueada y en la transacción del cambio: la que se va (si
    no estaba ya entre las recientes), la nueva, y la purga de lo de hace más de un año
    salvo las que aún se miran (auditoría v2, DB-F06).
    """
    ahora = ahora_utc_sin_zona()
    if saliente:
        recientes = await uow.password_history.find_recent_by_user(
            user_id, limit=CONTRASENAS_QUE_NO_SE_REPITEN
        )
        if saliente not in {h.password_hash for h in recientes}:
            await uow.password_history.save(
                PasswordHistory(
                    id=None,
                    user_id=user_id,
                    password_hash=saliente,
                    created_at=ahora - _ANTES_DE_LA_NUEVA,
                )
            )
    await uow.password_history.save(
        PasswordHistory(id=None, user_id=user_id, password_hash=nueva, created_at=ahora)
    )
    await uow.password_history.purge_older_than(
        user_id,
        before=ahora - RETENCION_DEL_HISTORIAL,
        keep_recent=CONTRASENAS_QUE_NO_SE_REPITEN,
    )
