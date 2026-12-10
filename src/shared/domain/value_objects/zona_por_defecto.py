"""
La zona horaria por defecto de la app: la de Madrid (ADR-064). La usan las horas de
silencio de los avisos, cuando la cuenta no guarda la suya; la usará también el día de una
partida en un enlace de invitación.
"""

from zoneinfo import ZoneInfo

ZONA_POR_DEFECTO = ZoneInfo("Europe/Madrid")
