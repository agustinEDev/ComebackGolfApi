"""
Quién lee cada cosa que se comparte (ADR-069, API-2).

| Caso | Tipo / alcance                       | Lo lee                            |
|------|--------------------------------------|-----------------------------------|
| A5   | Clasificación general, franja, Ryder | El de las clasificaciones         |
| A15  | Cualquier cosa de una partida rápida | El de la partida rápida           |
| A17  | Tarjeta de un torneo                 | El de las tarjetas de torneo      |
| A22  | Estadísticas                         | El de las estadísticas            |
"""

from uuid import uuid4

import pytest

from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
from src.modules.share.infrastructure.adapters.lector_adapter import LectorAdapter
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio
K, S = ShareKind, ShareScope


class _Lector:
    def __init__(self, nombre):
        self.nombre = nombre
        self.pedidas: list = []

    async def lee(self, scope, target_id, quien, es_admin, *, kind, subject_id):
        self.pedidas.append((scope, target_id, quien, es_admin, kind, subject_id))
        return self.nombre


@pytest.mark.parametrize(
    ("kind", "scope", "quien_lee"),
    [
        (K.STANDINGS, S.OVERALL, "clasificaciones"),
        (K.STANDINGS, S.ROUND, "clasificaciones"),
        (K.STANDINGS, S.RYDER_MATCH, "clasificaciones"),
        (K.STANDINGS, S.QUICK_MATCH, "rapida"),
        (K.SCORECARD, S.QUICK_MATCH, "rapida"),
        (K.SCORECARD, S.RYDER_MATCH, "tarjetas"),
        (K.SCORECARD, S.STROKE_GROUP, "tarjetas"),
        (K.STATS, S.PROFILE, "estadisticas"),
    ],
)
async def test_each_kind_and_scope_goes_to_its_reader(kind, scope, quien_lee):
    """
    Given: un tipo y un alcance
    When: se lee
    Then: lo lee el suyo, con todo lo que llegó
    """
    lectores = {n: _Lector(n) for n in ("clasificaciones", "tarjetas", "rapida", "estadisticas")}
    lector = LectorAdapter(
        clasificaciones=lectores["clasificaciones"],
        tarjetas=lectores["tarjetas"],
        rapida=lectores["rapida"],
        estadisticas=lectores["estadisticas"],
    )
    destino, jugador, yo = uuid4(), uuid4(), UserId.generate()

    leida = await lector.lee(scope, destino, yo, True, kind=kind, subject_id=jugador)

    assert leida == quien_lee
    assert lectores[quien_lee].pedidas == [(scope, destino, yo, True, kind, jugador)]
