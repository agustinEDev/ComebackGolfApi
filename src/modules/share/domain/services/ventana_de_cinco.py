"""La ventana de una clasificación compartida (ADR-068, casos B5-B9)."""

from src.modules.share.domain.value_objects.instantanea import FILAS_DE_LA_IMAGEN, ModoDeLaTabla


def ventana_de_cinco(filas: int, indice: int | None) -> tuple[int, int, ModoDeLaTabla]:
    """
    Las filas que salen en la imagen, como `[inicio, fin)`.

    Con quien comparte en la tabla (`indice`), cinco centradas en él (dos arriba y dos
    abajo), pegadas a los extremos. Sin él (no juega, o no tiene puesto), las cinco
    primeras: el podio.

    Raises:
        ValueError: Si el índice no es de la tabla
    """
    if indice is not None and not 0 <= indice < filas:
        raise ValueError("El índice no es de la tabla.")
    tamano = min(FILAS_DE_LA_IMAGEN, filas)
    if indice is None:
        return 0, tamano, ModoDeLaTabla.TOP
    inicio = min(max(indice - FILAS_DE_LA_IMAGEN // 2, 0), filas - tamano)
    return inicio, inicio + tamano, ModoDeLaTabla.WINDOW
