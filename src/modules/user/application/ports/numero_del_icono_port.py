"""
El número del icono de un usuario, calculado al enviar su aviso (ADR-063).

Lo cumple el caso de uso del número (`GetMyBadgeUseCase`, del módulo social), que la
composition root inyecta sin que este módulo lo importe.
"""

from typing import Protocol

from src.modules.user.domain.value_objects.user_id import UserId


class INumeroDelIcono(Protocol):
    """El número de ahora mismo, de 0 a 99."""

    async def de(self, user_id: UserId) -> int: ...
