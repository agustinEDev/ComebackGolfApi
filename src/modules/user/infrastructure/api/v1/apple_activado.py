"""
Con «Iniciar sesión con Apple» apagado (le falta alguna variable APPLE_*), todas sus
rutas responden 404, como si no existieran (ADR-060). Va como dependencia del router:
se mira antes que la sesión y que cualquier otra pieza de Apple.
"""

from fastapi import HTTPException, status

from src.config.settings import settings


def apple_activado() -> None:
    """
    Raises:
        HTTPException: 404 con Apple apagado
    """
    if not settings.apple_habilitado:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
