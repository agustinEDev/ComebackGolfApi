"""
La ventana de cinco de una clasificación compartida (ADR-069, casos B5-B9).

| Caso | Filas | Quien comparte        | Ventana      | Modo   |
|------|-------|-----------------------|--------------|--------|
| B5   | 32    | 14.º (índice 13)      | 12.º a 16.º  | WINDOW |
| B6   | 32    | 1.º / 2.º             | 1.º a 5.º    | WINDOW |
| B6   | 32    | último / penúltimo    | 28.º a 32.º  | WINDOW |
| B7   | 3     | 2.º                   | las 3        | WINDOW |
| B9   | 32    | sin puesto            | 1.º a 5.º    | TOP    |
| B9   | 3     | sin puesto            | las 3        | TOP    |
"""

import pytest

from src.modules.share.domain.services.ventana_de_cinco import ventana_de_cinco
from src.modules.share.domain.value_objects.instantanea import ModoDeLaTabla

W, T = ModoDeLaTabla.WINDOW, ModoDeLaTabla.TOP


@pytest.mark.parametrize(
    ("filas", "indice", "esperado"),
    [
        (32, 13, (11, 16, W)),  # B5
        (32, 0, (0, 5, W)),  # B6
        (32, 1, (0, 5, W)),  # B6
        (32, 31, (27, 32, W)),  # B6
        (32, 30, (27, 32, W)),  # B6
        (32, 2, (0, 5, W)),
        (32, 29, (27, 32, W)),
        (5, 4, (0, 5, W)),
        (3, 1, (0, 3, W)),  # B7
        (32, None, (0, 5, T)),  # B9
        (3, None, (0, 3, T)),  # B9
        (0, None, (0, 0, T)),
    ],
)
def test_b5_b9_window_of_five_centred_and_clamped(filas, indice, esperado):
    """
    Given: una clasificación de `filas` filas y el índice de quien comparte (o ninguno)
    When: se corta la ventana
    Then: cinco centradas en él, pegadas a los extremos; sin él, las cinco primeras
    """
    assert ventana_de_cinco(filas, indice) == esperado


def test_b5_index_out_of_the_table_raises():
    """
    Given: un índice fuera de la tabla
    When: se corta
    Then: ValueError (es un error de quien llama)
    """
    with pytest.raises(ValueError):
        ventana_de_cinco(3, 3)
