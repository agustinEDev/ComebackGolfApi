"""
Quien borra los datos personales de una cuenta que se anonimiza (2 dic 2026, ADR-059).

La fila de `users` la anonimiza la entidad; lo que cuelga de ella con datos personales
vive en tablas de varios módulos (sesiones y fotos de avatar en usuarios, amistades y
denuncias en social, invitaciones recibidas en competición). Cada módulo cumple este
puerto con su adaptador, sobre la sesión de la petición, y la composition root los
reúne: así todo va en la transacción del borrado, con la fila del usuario bloqueada.
"""

from collections.abc import Mapping
from typing import Protocol

from src.modules.user.domain.value_objects.user_id import UserId


class IBorradorDeDatosPersonales(Protocol):
    """Borra, en la transacción abierta, las filas con datos personales de una cuenta."""

    async def borra_los_de(self, user_id: UserId) -> Mapping[str, int]:
        """
        Returns:
            Cuántas filas tocó en cada tabla (por su nombre), para el log; sin datos
        """
        ...
