"""
El token de un enlace de invitación (ADR-066) va en la ruta: `/invite-links/{token}`,
`/join` y `/card` en la API, y `/i/{token}` en el front (llega en Referer). Quien lo
tiene entra, así que no se queda en los logs ni sale a Sentry: se tapa la parte de la
ruta que lo lleva. Lo demás (el sufijo, la query) sigue, para poder depurar.

Igual la referencia de un compartido (ADR-068): `/shares/{ref}` (ficha, tarjeta e imagen)
en la API y `/c/{ref}` en el front. Quien la tiene ve lo compartido. También con las letras
en porcentaje (`/%73hares/`), que el servidor entiende igual.
"""

import logging
import re


def _con_porcentajes(segmento: str) -> str:
    """
    El segmento con cada letra también en porcentaje, en mayúscula o minúscula
    (`%73hares` es `shares` para el servidor): una petición así no saca su token al log.
    """
    partes = []
    for letra in segmento:
        codigos = {f"%{ord(letra):02x}", f"%{ord(letra.upper()):02x}"} if letra.isalpha() else set()
        partes.append("(?:" + "|".join([re.escape(letra), *sorted(codigos)]) + ")")
    return "".join(partes)


_SEGMENTOS = ("invite-links", "i", "shares", "c")
_RUTA_CON_TOKEN = re.compile(
    "(/(?:" + "|".join(_con_porcentajes(s) for s in _SEGMENTOS) + r")/)[^/?#\s\"']+",
    re.IGNORECASE,
)
TAPADO = "[token]"


def tapa_los_tokens(texto: object) -> object:
    """El texto con el token de un enlace tapado; lo que no es texto, igual."""
    if isinstance(texto, str):
        return _RUTA_CON_TOKEN.sub(rf"\g<1>{TAPADO}", texto)
    return texto


class TapaLosTokensDelLogDeAcceso(logging.Filter):
    """Reescribe la ruta de cada línea del log de acceso de Uvicorn; no quita ninguna."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = tapa_los_tokens(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(tapa_los_tokens(a) for a in record.args)
        return True


def instala_en_el_log_de_acceso() -> None:
    """El filtro en `uvicorn.access`, una sola vez (el log sigue encendido)."""
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, TapaLosTokensDelLogDeAcceso) for f in logger.filters):
        logger.addFilter(TapaLosTokensDelLogDeAcceso())
