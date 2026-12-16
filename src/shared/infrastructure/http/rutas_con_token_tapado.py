"""
El token de un enlace de invitación (ADR-066) va en la ruta: `/invite-links/{token}`,
`/join` y `/card` en la API, y `/i/{token}` en el front (llega en Referer). Quien lo
tiene entra, así que no se queda en los logs ni sale a Sentry: se tapa la parte de la
ruta que lo lleva. Lo demás (el sufijo, la query) sigue, para poder depurar.

Igual la referencia de un compartido (ADR-068): `/shares/{ref}` (ficha, tarjeta e imagen)
en la API y `/c/{ref}` en el front. Quien la tiene ve lo compartido.
"""

import logging
import re

_RUTA_CON_TOKEN = re.compile(r"(/invite-links/|/i/|/shares/|/c/)[^/?#\s\"']+")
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
