"""
El aviso silencioso de las invitaciones que caducan solas (ADR-063, decisión del 4 dic 2026).

Una invitación sin responder cuenta en el número del icono de su invitado hasta su
`expires_at`. A esa hora deja de contar sin que nadie escriba nada, y el número se quedaba
alto. Esta vuelta (dentro de la tarea de las aperturas, cada minuto) avisa en silencio
(BADGE), **una vez por caducidad**: la marca y los avisos van en la misma transacción, y la
marca es única (con varios procesos, o tras un reinicio, la segunda no avisa).

El invitado es su cuenta y, además, la cuenta que tenga **verificado** el correo al que se
mandó (también le contaba, F-07). Mira el último día: una caída más larga deja sin
aviso lo que caducó antes (el número se corrige con el siguiente cambio).
"""

from collections.abc import Callable
from datetime import datetime, timedelta

from src.modules.competition.application.ports.invitaciones_caducadas_port import (
    IInvitacionesCaducadas,
)
from src.modules.competition.application.services.numero_del_icono import numeros_de
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.email import Email, InvalidEmailError
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

# Hasta dónde mira atrás cada vuelta, y las marcas que guarda (más que eso: una marca
# purgada nunca puede estar aún dentro de la ventana)
VENTANA = timedelta(days=1)
CONSERVA_LAS_MARCAS = timedelta(days=7)
# Las caducidades de una vuelta, como mucho: las demás, en la siguiente
TANDA = 500


class AvisaDeLasInvitacionesCaducadas:
    """Una vuelta: las invitaciones que caducaron y aún no se avisaron."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        caducadas: IInvitacionesCaducadas,
        usuarios: UserRepositoryInterface,
        buzon: IBuzonDeAvisos,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._uow = uow
        self._caducadas = caducadas
        self._usuarios = usuarios
        self._buzon = buzon
        self._reloj = reloj

    async def execute(self) -> int:
        """Avisa las caducidades que tocan. Devuelve a cuántos jugadores."""
        ahora = self._reloj()
        async with self._uow:
            invitados = await self._caducadas.marca_las_caducadas(
                ahora - VENTANA, ahora, ahora, TANDA
            )
            # A quien iba (su cuenta) y a quien tiene hoy verificado su correo: a los dos
            # les contaba (por cuenta y por correo, F-07)
            con_cuenta = {i.user_id for i in invitados if i.user_id is not None}
            correos = {i.email for i in invitados}
            jugadores = con_cuenta | await self._cuentas_verificadas(correos)
            await self._buzon.encola(numeros_de(jugadores))
        return len(jugadores)

    async def _cuentas_verificadas(self, correos: set[str]) -> set[UserId]:
        """Las cuentas que tienen verificado alguno de esos correos, en una consulta."""
        validos: list[Email] = []
        for correo in sorted(correos):
            try:
                validos.append(Email(correo))
            except InvalidEmailError:
                continue
        if not validos:
            return set()
        cuentas = await self._usuarios.find_by_emails(validos)
        return {c.id for c in cuentas if c.is_email_verified()}

    async def purga(self) -> int:
        """Las marcas de hace más de una semana, fuera."""
        async with self._uow:
            return await self._caducadas.purga(self._reloj() - CONSERVA_LAS_MARCAS)
