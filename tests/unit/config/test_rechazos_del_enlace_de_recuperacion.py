"""
El contador de rechazos de cada enlace de recuperación (ADR-057).

| Caso | Situación                                  | Resultado                     |
|------|--------------------------------------------|-------------------------------|
| R1   | rechazos seguidos del mismo enlace         | 1, 2, 3                       |
| R2   | dos enlaces                                | cada uno lleva los suyos      |
| R3   | pasada la hora de vida del enlace          | se olvida y vuelve a empezar  |
| R4   | reinicia                                   | todo a cero                   |
"""

from datetime import datetime, timedelta

from src.config.rechazos_del_enlace_de_recuperacion import RechazosDelEnlaceEnMemoria
from src.modules.user.domain.entities.user import PASSWORD_RESET_TOKEN_LIFETIME


class _Reloj:
    def __init__(self) -> None:
        self.ahora = datetime(2026, 11, 30, 10, 0)

    def __call__(self) -> datetime:
        return self.ahora


def test_r1_cuenta_los_rechazos_del_mismo_enlace():
    rechazos = RechazosDelEnlaceEnMemoria()

    assert [rechazos.apunta("h1") for _ in range(3)] == [1, 2, 3]


def test_r2_cada_enlace_lleva_los_suyos():
    rechazos = RechazosDelEnlaceEnMemoria()
    rechazos.apunta("h1")
    rechazos.apunta("h1")

    assert rechazos.apunta("h2") == 1


def test_r3_pasada_la_hora_del_enlace_se_olvida():
    reloj = _Reloj()
    rechazos = RechazosDelEnlaceEnMemoria(reloj)
    rechazos.apunta("h1")
    rechazos.apunta("h1")

    reloj.ahora += PASSWORD_RESET_TOKEN_LIFETIME
    assert rechazos.apunta("h1") == 1

    reloj.ahora += PASSWORD_RESET_TOKEN_LIFETIME - timedelta(seconds=1)
    assert rechazos.apunta("h1") == 2


def test_r4_reinicia_lo_pone_todo_a_cero():
    rechazos = RechazosDelEnlaceEnMemoria()
    rechazos.apunta("h1")

    rechazos.reinicia()

    assert rechazos.apunta("h1") == 1
