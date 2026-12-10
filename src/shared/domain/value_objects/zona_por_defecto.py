"""
La zona horaria por defecto de la app: la de Madrid (ADR-064). La usan las horas de
silencio de los avisos y el día de una partida en un enlace de invitación (ADR-066),
cuando la cuenta no guarda la suya.
"""

from zoneinfo import ZoneInfo

ZONA_POR_DEFECTO = ZoneInfo("Europe/Madrid")
