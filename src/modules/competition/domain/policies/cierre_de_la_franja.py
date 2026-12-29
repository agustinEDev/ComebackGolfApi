"""
Hasta cuándo se juega una franja de stroke play (decidido el 28 dic 2026).

Las partidas que nadie termina se cierran solas al **acabar el día siguiente**
a la jornada, a la hora del campo: como la partida rápida, con un día de margen
para los golpes anotados sin cobertura. Nació de un torneo que no se podía
completar porque tres jugadores, con los 18 hoyos validados, no pulsaron
«Entregar».

Sin zona —o con una que no existe—, UTC, como en la partida rápida: sin plazo
nadie cerraría nunca.

Una partida tocada hace menos de un día descansa: el organizador que reabre
una tarjeta pasado el plazo tiene 24 horas para corregirla sin que la vuelta
de cada hora se la cierre a medias (con 17 hoyos validados quedaría retirado).
"""

from datetime import UTC, date, datetime, time, timedelta

from src.modules.competition.domain.policies.enrollment_deadline import en_utc
from src.modules.competition.domain.policies.zona_horaria import zona_del_campo

# La jornada y el día siguiente, enteros
DIAS_PARA_ACABAR = 2
# Lo que se deja en paz una partida desde la última vez que se tocó
MARGEN_TRAS_TOCARLA = timedelta(hours=24)


def se_cierra_el(round_date: date, timezone: str | None) -> datetime:
    """
    El instante en que se cierra sola: las 00:00 de dos días después, en el campo.

    La medianoche se le PONE al día con la zona, no se convierte: convertirla la
    movería a la zona de quien mira.
    """
    zona = zona_del_campo(timezone) or UTC
    return datetime.combine(round_date + timedelta(days=DIAS_PARA_ACABAR), time(0), tzinfo=zona)


def ha_vencido(round_date: date, timezone: str | None, now: datetime) -> bool:
    """Si ya le toca cerrarse: desde la medianoche en punto."""
    return en_utc(now) >= se_cierra_el(round_date, timezone)


def descansa(tocada_el: datetime | None, now: datetime) -> bool:
    """Si se tocó hace menos del margen: todavía no se cierra sola. Sin fecha, no descansa."""
    return tocada_el is not None and en_utc(now) < en_utc(tocada_el) + MARGEN_TRAS_TOCARLA
