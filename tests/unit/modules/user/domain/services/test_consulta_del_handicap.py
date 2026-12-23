"""
La consulta única del hándicap federativo: por licencia si hay ficha confirmada,
por nombre idéntico si no (23 dic 2026).
"""

import pytest

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.handicap_errors import HandicapServiceUnavailableError
from src.modules.user.domain.services.consulta_del_handicap import (
    RespuestaFederativa,
    handicap_federativo,
)
from src.modules.user.domain.value_objects.ficha_federativa import FichaFederativa
from tests.fakes.mock_handicap_service import MockHandicapService

LICENCIA = "GC01234567"


def _usuario() -> User:
    return User.create("Lucas", "Prado-Torres Calvo", "lucas@example.com", "V@l1dP@ss123!", "ES")


def _ficha(handicap: float | None = 19.2, licencia: str = LICENCIA) -> FichaFederativa:
    return FichaFederativa(
        licencia=licencia, nombre="LUCAS MARIA PRADO TORRES CALVO", handicap=handicap
    )


async def test_sin_ficha_se_pregunta_por_el_nombre_legal():
    """Given una cuenta sin ficha, When se consulta, Then se busca por su nombre y no por licencia."""
    servicio = MockHandicapService(handicaps={"Lucas Prado-Torres Calvo": 12.3}, default=None)

    respuesta = await handicap_federativo(servicio, _usuario())

    assert respuesta.le_tiene is True
    assert respuesta.handicap == pytest.approx(12.3)
    assert servicio.licencias_consultadas == []


async def test_sin_ficha_y_sin_nombre_identico_no_hay_handicap():
    """Given una cuenta sin ficha y una ficha solo compatible, When se consulta, Then no se asigna sola."""
    servicio = MockHandicapService(default=None, fichas=[_ficha()])

    assert await handicap_federativo(servicio, _usuario()) == RespuestaFederativa(le_tiene=False)


async def test_con_ficha_se_pregunta_por_la_licencia_aunque_el_nombre_difiera():
    """Given una ficha confirmada, When se consulta, Then se usa su licencia y da su hándicap."""
    usuario = _usuario()
    usuario.confirma_ficha_federativa(LICENCIA)
    servicio = MockHandicapService(default=None, fichas=[_ficha()])

    assert (await handicap_federativo(servicio, usuario)).handicap == pytest.approx(19.2)
    assert servicio.licencias_consultadas == [LICENCIA]


async def test_con_ficha_no_se_mira_el_nombre_aunque_otro_lo_tenga_identico():
    """Given una ficha confirmada, When hay un homónimo de nombre idéntico, Then manda la licencia."""
    usuario = _usuario()
    usuario.confirma_ficha_federativa(LICENCIA)
    servicio = MockHandicapService(
        handicaps={"Lucas Prado-Torres Calvo": 3.0}, default=None, fichas=[_ficha(19.2)]
    )

    assert (await handicap_federativo(servicio, usuario)).handicap == pytest.approx(19.2)


async def test_con_ficha_que_ya_no_esta_en_la_federacion_no_hay_handicap():
    """Given una ficha confirmada que la RFEG ya no devuelve, When se consulta, Then None (no cae al nombre)."""
    usuario = _usuario()
    usuario.confirma_ficha_federativa(LICENCIA)
    servicio = MockHandicapService(handicaps={"Lucas Prado-Torres Calvo": 3.0}, default=None)

    assert await handicap_federativo(servicio, usuario) == RespuestaFederativa(le_tiene=False)


async def test_con_ficha_sin_handicap_legible_no_hay_handicap():
    """Given una ficha cuyo hándicap no se pudo leer, When se consulta, Then None."""
    usuario = _usuario()
    usuario.confirma_ficha_federativa(LICENCIA)
    servicio = MockHandicapService(default=None, fichas=[_ficha(handicap=None)])

    # Le tiene: que su ficha no traiga hándicap no es «no está» (enciende el aviso)
    assert await handicap_federativo(servicio, usuario) == RespuestaFederativa(le_tiene=True)


async def test_si_la_federacion_no_responde_el_error_sube():
    """Given la RFEG caída, When se consulta por licencia, Then el error llega a quien llama."""

    class Caida(MockHandicapService):
        async def buscar_por_licencia(self, licencia):
            raise HandicapServiceUnavailableError("caída")

    usuario = _usuario()
    usuario.confirma_ficha_federativa(LICENCIA)

    with pytest.raises(HandicapServiceUnavailableError):
        await handicap_federativo(Caida(), usuario)
