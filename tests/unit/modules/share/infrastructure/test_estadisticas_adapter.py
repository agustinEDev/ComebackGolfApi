"""
Las estadísticas del perfil, vistas desde compartir (ADR-068, API-2; casos A22, B20).

| Caso | Situación                                         | Resultado                            |
|------|---------------------------------------------------|--------------------------------------|
| B20  | Las suyas                                         | Hándicap, tendencia, mejor vuelta,   |
|      |                                                   | birdies (en bruto) y vueltas; FINAL  |
| A22  | Se leen siempre las de quien comparte             | Con su cuenta, nunca otra            |
"""

from types import SimpleNamespace

import pytest

from src.modules.share.domain.value_objects.instantanea import (
    EstadisticasDelPerfil,
    EstadoDelJuego,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
from src.modules.share.infrastructure.adapters.estadisticas_adapter import (
    LectorDeEstadisticasAdapter,
)
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio


class _Estadisticas:
    def __init__(self):
        self.pedidas: list = []

    async def execute(self, user_id):
        self.pedidas.append(("resumen", user_id))
        return SimpleNamespace(handicap=14.2, handicap_trend=-1.3, best_round=76, rounds_played=41)

    async def execute_breakdown(self, user_id):
        self.pedidas.append(("desglose", user_id))
        return SimpleNamespace(
            gross_distribution=SimpleNamespace(birdie_or_better=23),
            net_distribution=SimpleNamespace(birdie_or_better=99),
        )


async def test_b20_a22_stats_are_the_sharers_own():
    """
    Given: quien comparte, con 41 vueltas
    When: se leen sus estadísticas (aunque llegue otro destino)
    Then: las suyas (su cuenta), con los birdies en bruto y FINAL
    """
    yo = UserId.generate()
    estadisticas = _Estadisticas()

    leida = await LectorDeEstadisticasAdapter(estadisticas).lee(
        ShareScope.PROFILE, UserId.generate().value, yo, False, kind=ShareKind.STATS
    )

    assert leida.contenido == EstadisticasDelPerfil(14.2, -1.3, 76, 23, 41)
    assert leida.estado is EstadoDelJuego.FINAL
    assert estadisticas.pedidas == [("resumen", yo), ("desglose", yo)]
    assert leida.player_ids == ()
