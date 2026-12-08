"""
Las horas de silencio de los avisos (tabla del dueño del 4 dic 2026): de 23:00 a 08:00
en la hora del usuario. Las alertas que tocan entonces esperan a las 08:00; el número del
icono, que no suena, sale igual.

Las fechas van en UTC y sin zona, como el resto de la aplicación.
"""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

EMPIEZA = time(23, 0)
TERMINA = time(8, 0)


def _local(instante_utc: datetime, zona: ZoneInfo) -> datetime:
    return instante_utc.replace(tzinfo=UTC).astimezone(zona)


def en_silencio(instante_utc: datetime, zona: ZoneInfo) -> bool:
    """Si a esa hora (UTC) es de noche para el usuario: de 23:00 a 07:59."""
    hora = _local(instante_utc, zona).time()
    return hora >= EMPIEZA or hora < TERMINA


def fin_del_silencio(instante_utc: datetime, zona: ZoneInfo) -> datetime:
    """Las 08:00 (en su hora) siguientes a ese instante, en UTC y sin zona."""
    local = _local(instante_utc, zona)
    dia = local.date() if local.time() < TERMINA else local.date() + timedelta(days=1)
    # Con la zona al construirla: un cambio de hora esa noche no la mueve de las 08:00
    fin = datetime.combine(dia, TERMINA, tzinfo=zona)
    return fin.astimezone(UTC).replace(tzinfo=None)
