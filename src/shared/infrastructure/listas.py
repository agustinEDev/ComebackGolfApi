"""
Leer una variable de entorno con varios valores separados por comas.

Vivía en `src.config.arranque_seguro` (que la sigue reexportando); está aquí para que la
infraestructura la use sin importar la configuración (revisión de ADR-060).
"""


def en_lista(valor: str | None) -> list[str]:
    """Un valor separado por comas, sin huecos ni repetidos y en su orden."""
    vistos: list[str] = []
    for trozo in (valor or "").split(","):
        limpio = trozo.strip()
        if limpio and limpio not in vistos:
            vistos.append(limpio)
    return vistos
