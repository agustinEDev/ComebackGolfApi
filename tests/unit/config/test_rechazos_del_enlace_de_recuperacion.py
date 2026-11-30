"""
El contador de rechazos de cada enlace de recuperación (ADR-057).

| Caso | Situación                                         | Resultado                     |
|------|---------------------------------------------------|-------------------------------|
| R1   | tres intentos rechazados del mismo enlace         | 1, 2, 3 y el cuarto no reserva|
| R2   | tres intentos a la vez, sin acabar                | el cuarto no reserva          |
| R3   | un intento que acaba sin rechazo                  | libera su plaza               |
| R4   | dos enlaces                                       | cada uno lleva los suyos      |
| R5   | pasada la hora de vida del enlace                 | se olvida y vuelve a empezar  |
| R6   | reinicia                                          | todo a cero                   |
"""

from datetime import datetime

from src.config.rechazos_del_enlace_de_recuperacion import RechazosDelEnlaceEnMemoria
from src.modules.user.domain.entities.user import PASSWORD_RESET_TOKEN_LIFETIME


class _Reloj:
    def __init__(self) -> None:
        self.ahora = datetime(2026, 11, 30, 10, 0)

    def __call__(self) -> datetime:
        return self.ahora


def _rechazado(rechazos: RechazosDelEnlaceEnMemoria, clave: str) -> int:
    assert rechazos.reserva(clave)
    return rechazos.rechaza(clave)


def test_r1_tres_rechazos_y_el_cuarto_no_reserva():
    rechazos = RechazosDelEnlaceEnMemoria()

    assert [_rechazado(rechazos, "h1") for _ in range(3)] == [1, 2, 3]
    assert rechazos.reserva("h1") is False


def test_r2_tres_a_la_vez_y_el_cuarto_no_reserva():
    rechazos = RechazosDelEnlaceEnMemoria()

    assert [rechazos.reserva("h1") for _ in range(4)] == [True, True, True, False]


def test_r3_un_intento_sin_rechazo_libera_su_plaza():
    rechazos = RechazosDelEnlaceEnMemoria()
    for _ in range(3):
        assert rechazos.reserva("h1")
    rechazos.libera("h1")

    assert rechazos.reserva("h1") is True


def test_r4_cada_enlace_lleva_los_suyos():
    rechazos = RechazosDelEnlaceEnMemoria()
    for _ in range(3):
        _rechazado(rechazos, "h1")

    assert rechazos.reserva("h2") is True


def test_r5_pasada_la_hora_del_enlace_se_olvida():
    reloj = _Reloj()
    rechazos = RechazosDelEnlaceEnMemoria(reloj)
    for _ in range(3):
        _rechazado(rechazos, "h1")

    reloj.ahora += PASSWORD_RESET_TOKEN_LIFETIME

    assert rechazos.reserva("h1") is True


def test_r6_reinicia_lo_pone_todo_a_cero():
    rechazos = RechazosDelEnlaceEnMemoria()
    for _ in range(3):
        _rechazado(rechazos, "h1")

    rechazos.reinicia()

    assert rechazos.reserva("h1") is True
