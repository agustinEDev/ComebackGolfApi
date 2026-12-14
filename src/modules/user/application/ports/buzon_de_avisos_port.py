"""
La cola de avisos al móvil vista desde lo que los causa (ADR-063).

Cada caso de uso que cambia lo que un usuario debe saber (Actividad, una solicitud de
amistad, el número del icono) encola sus avisos **en su misma transacción**, con un
adaptador sobre la misma sesión que su unidad de trabajo: si lo que los causa se deshace,
los avisos también, y un proveedor caído nunca lo frena (se envían después, aparte).
Se llama dentro del `async with` de la unidad de trabajo, antes de que confirme.
"""

from collections.abc import Mapping, Sequence
from typing import Protocol

from src.modules.user.domain.value_objects.aviso_push import AvisoPush


class IBuzonDeAvisos(Protocol):
    """Encola avisos en la transacción abierta."""

    async def encola(self, avisos: Sequence[AvisoPush]) -> int:
        """
        Los de quien no tiene tokens, o causados por alguien bloqueado, no entran.
        Devuelve cuántos entraron.
        """
        ...

    async def traslada_origenes(self, de_a: Mapping[str, str]) -> None:
        """
        Las alertas aún por salir de un evento de Actividad pasan a apuntar al que lo
        sustituye (una noticia igual vuelta a publicar): su causa sigue ahí.
        """
        ...

    async def sustituye_alertas(self, de_a: Mapping[str, AvisoPush]) -> None:
        """
        Las alertas aún por salir de un evento de Actividad pasan a ser la del evento que
        lo sustituye con otro tipo: su motivo, sus datos, su actor, su grupo y su origen.
        No suena otra: la que ya salió se queda como estaba.
        """
        ...


class SinAvisos:
    """El buzón que no encola nada: el de los tests y lo que no avisa."""

    async def encola(self, avisos: Sequence[AvisoPush]) -> int:
        return 0

    async def traslada_origenes(self, de_a: Mapping[str, str]) -> None:
        return None

    async def sustituye_alertas(self, de_a: Mapping[str, AvisoPush]) -> None:
        return None


SIN_AVISOS = SinAvisos()
