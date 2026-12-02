"""
Bloquear la cuenta de quien guarda algo que la referencia (2 dic 2026, ADR-059).

Una inscripción, una competición o una partida rápida nuevas, o una invitación a alguien,
apuntan a una cuenta. Si se guardan justo después de que esa cuenta se anonimice, quedaría
una fila nueva de alguien que ya no está. Con la cuenta bloqueada (FOR KEY SHARE) en la
misma transacción, el borrado espera o, si ganó, aquí se ve que ya no está activa.
"""

from src.modules.user.domain.errors.user_errors import AccountNoLongerActiveError
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


async def bloquea_la_cuenta_activa(
    users: UserRepositoryInterface,
    user_id: UserId,
    si_no: type[Exception] | None = None,
    mensaje: str | None = None,
) -> None:
    """
    Bloquea la cuenta hasta el final de la transacción abierta, o lanza `si_no`: por
    defecto el 401 de una sesión sin cuenta; para otro jugador, el «no encontrado» (o
    «no vale») de quien llama, con `mensaje` si su ruta enseña el texto.
    """
    if await users.lock_active(user_id):
        return
    if si_no is None:
        # El texto fijo del 401, sin el id
        raise AccountNoLongerActiveError()
    raise si_no(mensaje or f"User not found: {user_id}")
