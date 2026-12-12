"""
La regla de la cola sin cobertura contra un hueco que cambia de manos (ADR-066): si un golpe
que esperaba en el móvil vale para el hueco que se ocupó o se liberó mientras tanto.

`annotated_at` lo pone el cliente y se compara con horas del servidor (cuándo se ocupó o se
liberó, cuándo empezó la partida): un móvil con el reloj mal puede ganar o perder por unos
minutos en el corte. Por eso lo que entra así solo rellena hoyos vacíos, como mucho uno más
que el último anotado en la partida al cambiar de manos, y lo acotan el margen de la cola
(la petición llega como mucho 6 h después del cambio) y que no sea anterior al inicio de la
partida (decisiones del dueño, 12 dic 2026). Del futuro no puede venir: tiene que ser anterior
al cambio, que ya pasó cuando llega la petición.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from src.shared.domain.services.instante_utc import en_utc_sin_zona

# Hasta cuándo, tras ocupar o liberar, llega lo que esperaba en la cola (hora del servidor)
MARGEN_DE_LA_COLA = timedelta(hours=6)


@dataclass(frozen=True)
class TramoDelHueco:
    """
    El tramo en el que el golpe pudo anotarse para ese hueco: de `desde` (si lo hay; incluido
    o no) a `hasta` (el cambio de manos, incluido), y el último hoyo con golpe en la partida
    en ese cambio (`ultimo_hoyo`). Sin `hasta` ni `ultimo_hoyo` (datos de antes), ninguno vale.
    """

    hasta: datetime | None
    ultimo_hoyo: int | None
    desde: datetime | None = None
    desde_incluido: bool = False

    def admite(
        self, anotado: datetime, hoyo: int, empezada: datetime | None, ahora: datetime
    ) -> bool:
        """Si el golpe del `hoyo`, anotado en `anotado` y recibido en `ahora`, vale."""
        if self.hasta is None or self.ultimo_hoyo is None or empezada is None:
            return False
        hora = en_utc_sin_zona(anotado)
        if self.desde is not None and (
            hora < self.desde if self.desde_incluido else hora <= self.desde
        ):
            return False
        return (
            empezada <= hora <= self.hasta
            and hoyo <= self.ultimo_hoyo + 1
            and ahora <= self.hasta + MARGEN_DE_LA_COLA
        )
