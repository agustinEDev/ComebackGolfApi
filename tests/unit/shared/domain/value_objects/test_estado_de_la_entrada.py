"""
Si se puede entrar en un torneo o una partida (ADR-066): una regla para los dos.

| Caso | Abierta | Plazas libres | Estado |
|------|---------|---------------|--------|
| S1   | sí      | 3             | OPEN   |
| S2   | sí      | 0             | FULL   |
| S3   | sí      | sin cupo      | OPEN   |
| S4   | no      | 3 / 0         | CLOSED |
"""

import pytest

from src.shared.domain.value_objects.estado_de_la_entrada import (
    EstadoDeLaEntrada,
    estado_de_la_entrada,
)


@pytest.mark.parametrize(
    ("abierta", "libres", "estado"),
    [
        (True, 3, EstadoDeLaEntrada.OPEN),
        (True, 0, EstadoDeLaEntrada.FULL),
        (True, None, EstadoDeLaEntrada.OPEN),
        (False, 3, EstadoDeLaEntrada.CLOSED),
        (False, 0, EstadoDeLaEntrada.CLOSED),
    ],
)
def test_state_of_entry_follows_open_and_free_places(abierta, libres, estado):
    """
    Given: si está abierta y sus plazas libres
    When: se calcula el estado
    Then: cerrada manda sobre llena; sin cupo, abierta es OPEN
    """
    assert estado_de_la_entrada(abierta=abierta, libres=libres) is estado
