"""
La hora del servidor, siempre en UTC (H5, 25 oct 2026; re-auditoría F-02).

Dos relojes y ninguno más: `ahora_utc_sin_zona()` para lo que se guarda o se compara con
fechas guardadas sin zona, y `ahora_en_utc()` para instantes con zona. Es el único módulo
que lee la hora como `datetime` (lo vigila `test_sin_reloj_local`); las marcas en segundos
de los tokens (JWT, CSRF) usan `time.time()`, que no depende de la zona.
`datetime.now()` sin zona da la hora LOCAL de la máquina y ruff lo prohíbe (DTZ005).

Las fechas de la partida rápida se guardan sin zona y en UTC (BE #635). Así
viajaban sin zona, y el navegador las tomaba como hora local: un instante de las
22:30 UTC salía como las 22:30 de Madrid. Con la zona, el cliente lo pone en su
hora local.
"""

from datetime import UTC, datetime


def en_utc(instante: datetime | None) -> datetime | None:
    """Sin zona se entiende UTC; con otra zona se pasa a UTC."""
    if instante is None:
        return None
    if instante.tzinfo is None:
        return instante.replace(tzinfo=UTC)
    return instante.astimezone(UTC)


def en_utc_sin_zona(instante: datetime) -> datetime:
    """En UTC y sin zona, como se guardan las fechas: sin zona se entiende ya UTC."""
    if instante.tzinfo is None:
        return instante
    return instante.astimezone(UTC).replace(tzinfo=None)


def ahora_utc_sin_zona() -> datetime:
    """
    Ahora, en UTC y sin zona: como se guardan las fechas de la partida rápida
    (BE #635). `datetime.now()` daba la hora LOCAL del servidor, que solo es UTC
    en Render; en otra zona las fechas salían desplazadas.
    """
    return datetime.now(UTC).replace(tzinfo=None)


def ahora_en_utc() -> datetime:
    """Ahora, en UTC y con zona: para comparar con instantes que llevan la suya."""
    return datetime.now(UTC)
