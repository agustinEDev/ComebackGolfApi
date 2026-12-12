"""
La sesión del resumen público (`/summary`, ADR-066): si vale, el usuario; con el token
caducado o inválido, el 401 de siempre (la web refresca y repite); sin los Términos
aceptados o con un fallo inesperado al leerla, un visitante, nunca un 500.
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


async def test_an_expired_or_invalid_token_lets_the_401_through(monkeypatch):
    """Given un 401 al leerla (token caducado o inválido) / Then el 401, para refrescar."""
    with pytest.raises(HTTPException) as error:
        await _con(monkeypatch, HTTPException(status_code=401))

    assert error.value.status_code == 401


async def test_terms_not_accepted_is_a_visitor(monkeypatch, caplog):
    """Given sin los Términos vigentes aceptados / Then visitante (None), sin aviso: no es un fallo."""
    from src.config.terms_guard import TermsNotAcceptedError

    with caplog.at_level(logging.WARNING, logger=competicion_agenda.__name__):
        quien = await _con(monkeypatch, TermsNotAcceptedError())

    assert quien is None
    assert caplog.text == ""


async def test_any_other_failure_is_a_visitor_with_a_warning(monkeypatch, caplog):
    """Given un fallo cualquiera al leerla / Then visitante y un aviso sin el mensaje."""
    with caplog.at_level(logging.WARNING, logger=competicion_agenda.__name__):
        quien = await _con(monkeypatch, RuntimeError("secreto-de-la-cookie"))

    assert quien is None
    assert "RuntimeError" in caplog.text
    assert "secreto-de-la-cookie" not in caplog.text
