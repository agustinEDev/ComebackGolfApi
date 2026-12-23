"""El refresco del hándicap con la RFEG antes de usarlo en una competición.

Vivía dentro de la generación de partidos (HM-1a). Sale a su propio servicio
porque el stroke play lo necesita también al fijar la categoría de cada jugador
(BE #251), con las mismas reglas: solo en España, como mucho una vez al
día, y sin bloquear nunca lo que se está haciendo.
"""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.competition.application.services.refresco_rfeg import RefrescoRfeg
from src.modules.competition.domain.services.refresco_de_handicaps_service import (
    ResultadoRefresco,
)
from src.shared.domain.services.instante_utc import ahora_en_utc


def _jugador(pais: str | None = "ES", actualizado: datetime | None = None):
    jugador = MagicMock()
    jugador.rfeg_licence = None
    jugador.country_code = None if pais is None else MagicMock(value=pais)
    jugador.handicap_updated_at = actualizado
    jugador.get_full_name.return_value = "Jaime Ortega"
    return jugador


def _servicio(respuesta=12.3, falla: bool = False):
    servicio = MagicMock()
    servicio.search_handicap = AsyncMock(
        side_effect=ConnectionError("RFEG caída") if falla else None, return_value=respuesta
    )
    return servicio


def _repositorio(falla: bool = False):
    repo = MagicMock()
    repo.save = AsyncMock(side_effect=RuntimeError("BD caída") if falla else None)
    return repo


@pytest.mark.asyncio
class TestRefrescoRfeg:
    async def test_un_jugador_espanol_sin_refrescar_hoy_se_actualiza_y_se_guarda(self):
        jugador, servicio, repo = _jugador(), _servicio(12.3), _repositorio()

        await RefrescoRfeg(servicio, repo).si_toca(jugador)

        servicio.search_handicap.assert_awaited_once_with("Jaime Ortega")
        jugador.update_handicap.assert_called_once_with(12.3)
        repo.save.assert_awaited_once_with(jugador)

    async def test_si_lo_refresco_ayer_tambien(self):
        jugador = _jugador(actualizado=ahora_en_utc() - timedelta(days=1))
        servicio = _servicio()

        await RefrescoRfeg(servicio, _repositorio()).si_toca(jugador)

        servicio.search_handicap.assert_awaited_once()

    @pytest.mark.parametrize("pais", ["FR", None])
    async def test_fuera_de_espana_no_se_pregunta(self, pais):
        servicio = _servicio()

        await RefrescoRfeg(servicio, _repositorio()).si_toca(_jugador(pais=pais))

        servicio.search_handicap.assert_not_awaited()

    async def test_si_ya_se_refresco_hoy_no_se_pregunta_otra_vez(self):
        servicio = _servicio()

        await RefrescoRfeg(servicio, _repositorio()).si_toca(_jugador(actualizado=ahora_en_utc()))

        servicio.search_handicap.assert_not_awaited()

    async def test_sin_servicio_de_la_rfeg_no_hace_nada(self):
        jugador = _jugador()

        await RefrescoRfeg(None, _repositorio()).si_toca(jugador)

        jugador.update_handicap.assert_not_called()

    async def test_si_la_rfeg_falla_se_sigue_sin_tocar_nada(self):
        jugador, repo = _jugador(), _repositorio()

        await RefrescoRfeg(_servicio(falla=True), repo).si_toca(jugador)

        jugador.update_handicap.assert_not_called()
        repo.save.assert_not_awaited()

    async def test_si_la_rfeg_no_lo_encuentra_no_se_toca(self):
        jugador, repo = _jugador(), _repositorio()

        await RefrescoRfeg(_servicio(respuesta=None), repo).si_toca(jugador)

        jugador.update_handicap.assert_not_called()
        repo.save.assert_not_awaited()

    async def test_si_falla_el_guardado_tampoco_se_rompe_nada(self):
        jugador = _jugador()

        await RefrescoRfeg(_servicio(), _repositorio(falla=True)).si_toca(jugador)

        jugador.update_handicap.assert_called_once_with(12.3)


@pytest.mark.asyncio
class TestConsultarElDiaDeJuego:
    """A las 3:00 se pregunta siempre, y se dice qué pasó (BE #502)."""

    async def test_se_pregunta_aunque_ya_se_refrescara_hoy(self):
        jugador = _jugador(actualizado=ahora_en_utc())
        servicio, repo = _servicio(12.3), _repositorio()

        resultado = await RefrescoRfeg(servicio, repo).consultar(jugador)

        assert resultado is ResultadoRefresco.ACTUALIZADO
        jugador.update_handicap.assert_called_once_with(12.3)
        repo.save.assert_awaited_once_with(jugador)

    @pytest.mark.parametrize("pais", ["FR", None])
    async def test_sin_licencia_espanola_no_se_pregunta(self, pais):
        servicio = _servicio()

        resultado = await RefrescoRfeg(servicio, _repositorio()).consultar(_jugador(pais=pais))

        assert resultado is ResultadoRefresco.SIN_LICENCIA_ESPANOLA
        servicio.search_handicap.assert_not_awaited()

    async def test_si_no_lo_encuentra_lo_dice_y_no_toca_nada(self):
        jugador, repo = _jugador(), _repositorio()

        resultado = await RefrescoRfeg(_servicio(respuesta=None), repo).consultar(jugador)

        assert resultado is ResultadoRefresco.NO_ENCONTRADO
        jugador.update_handicap.assert_not_called()
        repo.save.assert_not_awaited()

    async def test_si_la_rfeg_no_responde_es_un_fallo(self):
        jugador = _jugador()

        resultado = await RefrescoRfeg(_servicio(falla=True), _repositorio()).consultar(jugador)

        assert resultado is ResultadoRefresco.FALLIDO
        jugador.update_handicap.assert_not_called()

    async def test_si_no_se_puede_guardar_es_un_fallo(self):
        resultado = await RefrescoRfeg(_servicio(), _repositorio(falla=True)).consultar(_jugador())

        assert resultado is ResultadoRefresco.FALLIDO

    async def test_sin_servicio_de_la_rfeg_es_un_fallo(self):
        assert await RefrescoRfeg(None, _repositorio()).consultar(_jugador()) is (
            ResultadoRefresco.FALLIDO
        )
