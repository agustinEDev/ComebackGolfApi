"""
La sesión del resumen público (`/summary`): si la hay y vale, el usuario; si no, o si falla
cualquier cosa al leerla, como a un visitante, nunca un 401 ni un 500 (ADR-066).
"""

import logging

import pytest
from fastapi import HTTPException

from src.config.dependencies import competicion_agenda
from src.config.dependencies.competicion_agenda import get_current_user_si_vale

pytestmark = pytest.mark.asyncio


async def _con(monkeypatch, efecto):
    async def _optional(_request, _credentials, _uow):
        if isinstance(efecto, Exception):
            raise efecto
        return efecto

    monkeypatch.setattr(competicion_agenda, "get_current_user_optional", _optional)
    return await get_current_user_si_vale(None, "cookie", None)


async def test_a_valid_session_gives_the_user(monkeypatch):
    """Given una sesión que vale / Then el usuario."""
    assert await _con(monkeypatch, "usuario") == "usuario"


async def test_an_invalid_session_is_a_visitor(monkeypatch):
    """Given un 401 al leerla / Then visitante (None)."""
    assert await _con(monkeypatch, HTTPException(status_code=401)) is None


async def test_any_other_failure_is_a_visitor_with_a_warning(monkeypatch, caplog):
    """Given un fallo cualquiera al leerla / Then visitante y un aviso sin el mensaje."""
    with caplog.at_level(logging.WARNING, logger=competicion_agenda.__name__):
        quien = await _con(monkeypatch, RuntimeError("secreto-de-la-cookie"))

    assert quien is None
    assert "RuntimeError" in caplog.text
    assert "secreto-de-la-cookie" not in caplog.text
