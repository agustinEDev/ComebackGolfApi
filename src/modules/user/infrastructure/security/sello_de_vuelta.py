"""
El sello de vuelta de Apple (ADR-060), el adaptador de ISelloDeVuelta.

Un JSON `{code, from_app, iat, first_name?, last_name?}` cifrado con el contexto de los
tickets: el código de Apple no va en claro por la URL del front, y un ticket vale 5
minutos. Un refresh token cifrado (otro contexto) no se abre como ticket.
"""

import json
import time
from collections.abc import Callable

from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_SELLO_DE_VUELTA,
    ICifradoDeSecretos,
    SecretoIlegibleError,
)
from src.modules.user.application.ports.sello_de_vuelta_port import (
    ISelloDeVuelta,
    TicketInvalidoError,
    VueltaDeApple,
)

VIGENCIA_DEL_TICKET = 300  # segundos
# Lo que se admite de un reloj adelantado (varias instancias detrás del balanceador)
_MARGEN_DEL_RELOJ = 60


class SelloDeVuelta(ISelloDeVuelta):
    """El ticket de vuelta, sobre el cifrado de secretos."""

    def __init__(
        self,
        cifrado: ICifradoDeSecretos,
        *,
        reloj: Callable[[], float] = time.time,
        vigencia: int = VIGENCIA_DEL_TICKET,
    ):
        self._cifrado = cifrado
        self._reloj = reloj
        self._vigencia = vigencia

    def sella(
        self,
        code: str,
        *,
        from_app: bool,
        first_name: str | None = None,
        last_name: str | None = None,
    ) -> str:
        if not code:
            raise ValueError("A code is required")
        datos: dict[str, object] = {
            "code": code,
            "from_app": bool(from_app),
            "iat": int(self._reloj()),
        }
        if first_name:
            datos["first_name"] = first_name
        if last_name:
            datos["last_name"] = last_name
        return self._cifrado.cifra(
            json.dumps(datos, separators=(",", ":")), contexto=CONTEXTO_SELLO_DE_VUELTA
        )

    def abre(self, ticket: str) -> VueltaDeApple:
        try:
            datos = json.loads(self._cifrado.descifra(ticket, contexto=CONTEXTO_SELLO_DE_VUELTA))
        except (SecretoIlegibleError, ValueError):
            raise TicketInvalidoError("Invalid return ticket") from None
        if not isinstance(datos, dict):
            raise TicketInvalidoError("Invalid return ticket")
        code, from_app, iat = datos.get("code"), datos.get("from_app"), datos.get("iat")
        first_name, last_name = datos.get("first_name"), datos.get("last_name")
        if (
            not isinstance(code, str)
            or not code
            or not isinstance(from_app, bool)
            # bool es int: un `true` no es una hora
            or not isinstance(iat, int)
            or isinstance(iat, bool)
            or not isinstance(first_name, str | None)
            or not isinstance(last_name, str | None)
        ):
            raise TicketInvalidoError("Invalid return ticket")
        ahora = self._reloj()
        if iat > ahora + _MARGEN_DEL_RELOJ or ahora - iat > self._vigencia:
            raise TicketInvalidoError("Invalid return ticket")
        return VueltaDeApple(
            code=code, from_app=from_app, iat=iat, first_name=first_name, last_name=last_name
        )
