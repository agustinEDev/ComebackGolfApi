"""
Borrar una cuenta es anonimizarla (2 dic 2026, ADR-059): una sola regla para el borrado
del propio usuario y el del administrador.

Con la fila del usuario ya bloqueada por quien llama, y en su transacción:
1. Lo que la retiene (ActividadDeLaCuenta). Si hay algo, AccountInActiveCompetitionError
   con la lista, y nada cambia.
2. El refresh token de sus vínculos (Apple), a la cola de revocaciones (ADR-060).
3. Las tablas con datos personales que cuelgan de ella, borradas por los adaptadores de
   cada módulo, antes de tocar la fila: alguno busca por su correo (invitaciones).
4. La fila, anonimizada: «Jugador eliminado», sin correo, contraseña ni datos, inactiva.
   Lo jugado con los demás (golpes, partidos, torneos y partidas que creó,
   campos que pidió) sigue apuntando a la cuenta: nada de la tabla `users` se borra, así
   que ninguna clave ajena en cascada se lleva lo de otros.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Protocol

from src.modules.user.application.exceptions import AccountInActiveCompetitionError
from src.modules.user.application.ports.datos_personales_port import (
    IBorradorDeDatosPersonales,
)
from src.modules.user.application.services.actividad_de_la_cuenta import (
    SolicitudYaNoPendienteError,
)
from src.modules.user.application.services.encola_la_revocacion import encola_la_revocacion
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.account_blocker import AccountBlocker
from src.modules.user.domain.value_objects.user_id import UserId


class LoQueLaRetiene(Protocol):
    """Lo que impide borrar una cuenta todavía (ActividadDeLaCuenta)."""

    async def lo_que_la_retiene(self, user_id: UserId) -> list[AccountBlocker]: ...

    async def retira_sus_solicitudes(self, user_id: UserId) -> int:
        """Sus solicitudes pendientes, retiradas: no retienen la cuenta (11 dic 2026)."""
        ...


class AnonimizaLaCuenta:
    """La regla común de los dos borrados: qué la retiene y quién borra sus datos."""

    def __init__(self, actividad: LoQueLaRetiene, borradores: Sequence[IBorradorDeDatosPersonales]):
        """
        Args:
            actividad: Lo que impide borrarla todavía (ActividadDeLaCuenta)
            borradores: Quienes borran sus datos personales en las tablas de cada módulo
        """
        self._actividad = actividad
        self._borradores = borradores

    async def _retira_sus_solicitudes(self, user_id: UserId) -> int:
        """
        Sus solicitudes, retiradas. Si una pasó a aprobada o invitada mientras, se vuelve a
        mirar lo que la retiene: con algo, 409 con eso; sin nada (ya no estaba), se retiran
        otra vez. Nunca un 409 con la lista vacía.
        """
        try:
            return await self._actividad.retira_sus_solicitudes(user_id)
        except SolicitudYaNoPendienteError as e:
            retenida = await self._actividad.lo_que_la_retiene(user_id)
            if retenida:
                raise AccountInActiveCompetitionError(retenida) from e
        return await self._actividad.retira_sus_solicitudes(user_id)

    async def en_la_transaccion_abierta(
        self,
        uow: UserUnitOfWorkInterface,
        user: User,
        ahora: datetime,
        *,
        encoladas: list[RevocacionPendiente] | None = None,
    ) -> Mapping[str, int]:
        """
        Anonimiza la cuenta, ya bloqueada por quien llama, si nada la retiene.

        Args:
            encoladas: Si se da, ahí quedan las revocaciones encoladas, para que quien
                llama las intente tras confirmar la transacción (IntentaLasRevocaciones)

        Returns:
            Cuántas filas se borraron en cada tabla, para el log y la auditoría

        Raises:
            AccountInActiveCompetitionError: si está en algo que sigue en juego (nada cambia)
        """
        retenida = await self._actividad.lo_que_la_retiene(user.id)
        if retenida:
            raise AccountInActiveCompetitionError(retenida)
        # Sus solicitudes pendientes se retiran solas (decisión del dueño, 11 dic 2026). Si
        # una dejó de estarlo mientras (la aprobaron), lo que la retiene ya es otro
        solicitudes = await self._retira_sus_solicitudes(user.id)

        # Los tokens de sus vínculos (Apple), a la cola de revocaciones ANTES de que los
        # borradores quiten las filas que los guardan (ADR-060)
        for vinculo in await uow.oauth_accounts.find_by_user_id(user.id):
            encoladas_del_vinculo = await encola_la_revocacion(uow, vinculo)
            if encoladas is not None:
                encoladas.extend(encoladas_del_vinculo)
        borradas: dict[str, int] = {}
        for borrador in self._borradores:
            borradas.update(await borrador.borra_los_de(user.id))
        user.anonimiza(ahora)
        await uow.users.save(user)
        return {**borradas, "enrollment_requests_withdrawn": solicitudes}
