"""
Lo que el módulo social sabe de la causa de un aviso al móvil (ADR-063): si hay un bloqueo
entre dos cuentas y si el origen de una alerta (un evento de Actividad, una solicitud de
amistad) sigue ahí.

Lo cumple un adaptador del módulo social, que la composition root inyecta: la cola de
avisos no lee tablas de otro módulo. Se mira al encolar (un bloqueo) y otra vez al enviar
(un bloqueo de después, la solicitud contestada, el aviso retirado).
"""

from collections.abc import Collection
from typing import Protocol

from src.modules.user.domain.value_objects.aviso_push import PushSource
from src.modules.user.domain.value_objects.user_id import UserId

Pareja = tuple[UserId, UserId]
Origen = tuple[PushSource, str]


class ICausasDeLosAvisos(Protocol):
    """Bloqueos y orígenes, en la transacción abierta."""

    async def bloqueadas(self, parejas: Collection[Pareja]) -> set[Pareja]:
        """De esas parejas (destinatario, actor), las que tienen un bloqueo, en cualquier sentido."""
        ...

    async def siguen(self, origenes: Collection[Origen]) -> set[Origen]:
        """
        De esos orígenes, los que siguen ahí: el evento de Actividad, o la solicitud de
        amistad aún pendiente.
        """
        ...


class SinCausasRetiradas:
    """Sin bloqueos y con todo en su sitio: el de los tests que no lo miran."""

    async def bloqueadas(self, parejas: Collection[Pareja]) -> set[Pareja]:
        return set()

    async def siguen(self, origenes: Collection[Origen]) -> set[Origen]:
        return set(origenes)


SIN_CAUSAS_RETIRADAS = SinCausasRetiradas()
