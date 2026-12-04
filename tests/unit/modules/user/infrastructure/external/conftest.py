"""Lo común a los tests de los adaptadores externos."""

import pytest

from src.config.settings import settings


@pytest.fixture(autouse=True)
def google_configurado(monkeypatch):
    """
    Un Google configurado de mentira: tests/conftest.py vacía las credenciales de Google
    (los tests nunca llaman a Google), y sin ellas el canje ni lo intenta. Los tests de su
    adaptador, que cortan httpx con mocks, necesitan verlo configurado.
    """
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "client-id-de-prueba")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "secreto-de-prueba")
