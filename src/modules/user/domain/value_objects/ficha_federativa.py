"""
Ficha federativa - Domain Layer

Lo que la federación dice de un jugador: su licencia, su nombre tal y como lo
tiene escrito, su club y su hándicap.
"""

import re
from dataclasses import dataclass

# Dos letras de la federación y el número (`GC01234567`). Se admite
# algo más ancho que lo visto para no dejar fuera una licencia con otra forma,
# pero nunca espacios ni signos: es lo que se manda como consulta a la federación
_FORMA_DE_LA_LICENCIA = re.compile(r"^[A-Z0-9]{6,20}$")


# Solo a las cuentas de España se las busca en la federación (la RFEG)
PAIS_DE_LA_FEDERACION = "ES"

# El aviso fijo «Confirma tu ficha federativa» de la cuenta (`users.rfeg_notice`):
# pendiente (la federación no le encontró) o apagado por él («No estoy federado»).
# Sin valor: no hay nada que avisar
AVISO_PENDIENTE = "PENDING"
AVISO_APAGADO = "NOT_FEDERATED"


class LicenciaFederativaNoValidaError(ValueError):
    """La licencia no tiene forma de licencia federativa."""


def normalizar_licencia(licencia: str) -> str:
    """
    La licencia en mayúsculas y sin espacios alrededor, como la guarda la federación.

    Raises:
        LicenciaFederativaNoValidaError: Si no son de 6 a 20 letras o cifras
    """
    limpia = (licencia or "").strip().upper()
    if not _FORMA_DE_LA_LICENCIA.fullmatch(limpia):
        raise LicenciaFederativaNoValidaError("The federation licence is not valid")
    return limpia


@dataclass(frozen=True)
class FichaFederativa:
    """
    Una ficha de la federación.

    El hándicap puede faltar: una ficha sin hándicap legible sigue siendo la
    ficha de alguien, y se puede confirmar aunque no dé hándicap todavía.
    """

    licencia: str
    nombre: str
    club: str | None = None
    federacion: str | None = None
    handicap: float | None = None
