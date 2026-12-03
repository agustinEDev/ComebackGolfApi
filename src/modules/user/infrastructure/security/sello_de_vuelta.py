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
# Topes: un código de Apple son unas decenas de caracteres, un nombre poco más; nada de
# eso pasa de aquí, y el ticket va en una URL
LONGITUD_MAXIMA_DEL_CODIGO = 512
LONGITUD_MAXIMA_DEL_NOMBRE = 100
# Lo que se cifra, en bytes UTF-8 del JSON: los topes de arriba son de caracteres, y un
# carácter pesa hasta 4 bytes (o 6, escapado). Con 512 de código y dos nombres de 100 de
# 4 bytes caben de sobra; lo que no quepa no se sella
LONGITUD_MAXIMA_DEL_CONTENIDO = 1536
# El ticket que sale de ese contenido: id de clave (8) + «.» + base64url sin relleno de
# nonce (12) + contenido + etiqueta (16). Todo lo que se sella cabe, y se abre
LONGITUD_MAXIMA_DEL_TICKET = 9 + -(-4 * (12 + LONGITUD_MAXIMA_DEL_CONTENIDO + 16) // 3)


def _cabe(valor: object, tope: int) -> bool:
    """Un texto (o nada) que no pasa del tope."""
    return valor is None or (isinstance(valor, str) and len(valor) <= tope)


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
        if not code or len(code) > LONGITUD_MAXIMA_DEL_CODIGO:
            raise ValueError("A code of a sane length is required")
        if not _cabe(first_name, LONGITUD_MAXIMA_DEL_NOMBRE) or not _cabe(
            last_name, LONGITUD_MAXIMA_DEL_NOMBRE
        ):
            raise ValueError("Name too long")
        datos: dict[str, object] = {
            "code": code,
            "from_app": bool(from_app),
            "iat": int(self._reloj()),
        }
        if first_name:
            datos["first_name"] = first_name
        if last_name:
            datos["last_name"] = last_name
        # Sin escapar a \uXXXX lo que no es ASCII: se mide en bytes, que es lo que se cifra
        contenido = json.dumps(datos, separators=(",", ":"), ensure_ascii=False)
        if len(contenido.encode("utf-8")) > LONGITUD_MAXIMA_DEL_CONTENIDO:
            raise ValueError("Return ticket content too large")
        return self._cifrado.cifra(contenido, contexto=CONTEXTO_SELLO_DE_VUELTA)

    def abre(self, ticket: str) -> VueltaDeApple:
        if len(ticket) > LONGITUD_MAXIMA_DEL_TICKET:
            raise TicketInvalidoError("Invalid return ticket")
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
            or len(code) > LONGITUD_MAXIMA_DEL_CODIGO
            or not isinstance(from_app, bool)
            # bool es int: un `true` no es una hora
            or not isinstance(iat, int)
            or isinstance(iat, bool)
            or not _cabe(first_name, LONGITUD_MAXIMA_DEL_NOMBRE)
            or not _cabe(last_name, LONGITUD_MAXIMA_DEL_NOMBRE)
        ):
            raise TicketInvalidoError("Invalid return ticket")
        ahora = self._reloj()
        if iat > ahora + _MARGEN_DEL_RELOJ or ahora - iat > self._vigencia:
            raise TicketInvalidoError("Invalid return ticket")
        return VueltaDeApple(
            code=code, from_app=from_app, iat=iat, first_name=first_name, last_name=last_name
        )
