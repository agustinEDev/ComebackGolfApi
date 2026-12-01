"""
La regla de qué impide borrar del todo una cuenta (ActividadDeLaCuenta, 1 dic 2026).

| Caso | Situación                                              | Resultado                       |
|------|--------------------------------------------------------|---------------------------------|
| A1   | inscrito (aprobado) en una competición sin terminar    | motivo «enrolled»               |
| A2   | emparejado en un partido, sin golpes                   | motivo «paired»                 |
| A3   | sin nada                                               | sin motivos                     |
| A4   | leída en la transacción abierta                        | no abre ni cierra ninguna UoW   |
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.services.actividad_de_la_cuenta import ActividadDeLaCuenta
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio


def _uow(**repos):
    uow = MagicMock()
    uow.__aenter__ = AsyncMock(return_value=uow)
    uow.__aexit__ = AsyncMock(return_value=False)
    for nombre, repo in repos.items():
        setattr(uow, nombre, repo)
    return uow


def _actividad(inscrito=False, emparejado=False):
    def repo(**metodos):
        r = MagicMock()
        for nombre, valor in metodos.items():
            setattr(r, nombre, AsyncMock(return_value=valor))
        return r

    competition = _uow(
        competitions=repo(count_by_creator=0),
        hole_scores=repo(exists_by_player=False),
        drafts=repo(exists_by_captain=False),
        partidas=repo(existe_con_jugador=False),
        enrollments=repo(exists_approved_in_unfinished_competition=inscrito),
        matches=repo(exists_with_player=emparejado),
    )
    quick = _uow(quick_matches=repo(exists_created_by=False))
    golf = _uow(golf_courses=repo(count_by_creator=0))
    return ActividadDeLaCuenta(competition, quick, golf), (competition, quick, golf)


@pytest.mark.parametrize(
    ("inscrito", "emparejado", "esperado"),
    [
        (True, False, ["is enrolled in a competition that is not finished"]),
        (False, True, ["is paired in one or more matches"]),
        (False, False, []),
    ],
)
async def test_los_motivos_cuentan_la_inscripcion_viva_y_el_emparejamiento(
    inscrito, emparejado, esperado
):
    """
    Given: Una cuenta inscrita en una competición viva, emparejada en un partido, o nada
    When: Se piden los motivos (por los dos caminos)
    Then: Sale el motivo de cada cosa, y sin nada no sale ninguno
    """
    actividad, _ = _actividad(inscrito, emparejado)
    user_id = UserId.generate()

    assert await actividad.motivos(user_id) == esperado
    assert await actividad.motivos_en_la_transaccion_abierta(user_id) == esperado


async def test_leer_en_la_transaccion_abierta_no_abre_ni_cierra_ninguna():
    """
    Given: Las tres unidades de trabajo
    When: Se piden los motivos dentro de la transacción de quien llama
    Then: No se entra en ninguna: entrar confirmaría la transacción y soltaría el bloqueo
          de la fila del usuario
    """
    actividad, uows = _actividad()

    await actividad.motivos_en_la_transaccion_abierta(UserId.generate())

    for uow in uows:
        uow.__aenter__.assert_not_awaited()
        uow.__aexit__.assert_not_awaited()
