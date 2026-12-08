"""
Los valores enviados a Postgres no salen en los errores de SQLAlchemy (ADR-063, CodeRabbit).

Un fallo de una consulta (un `lock_timeout`, por ejemplo) lo registra el middleware de
errores con su texto, y ese texto llevaba los parámetros: el token de avisos del candado,
entre otros. El motor de la API, y el de los tests que lo imitan, van con
`hide_parameters=True`.
"""

from contextlib import aclosing

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from main import app as fastapi_app
from src.config.database import async_engine
from src.config.dependencies import get_db_session

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_the_api_engine_hides_bound_parameters():
    """Given el motor de la API / Then esconde los parámetros en sus errores."""
    assert async_engine.sync_engine.hide_parameters is True


async def test_a_lock_timeout_error_does_not_show_the_token_of_the_lock(client):
    """
    Given: El candado de un token de avisos cogido por otra transacción, y esta con un tope
           de espera corto (el caso del `lock_timeout` del guardado)
    When: Esta intenta cogerlo y se rinde
    Then: El texto del error, el que registraría el middleware, no lleva el token
    """
    sesiones = fastapi_app.dependency_overrides[get_db_session]
    clave = {"clave": "push-token:token-secreto-123"}
    candado = text("SELECT pg_advisory_xact_lock(hashtextextended(:clave, 0))")
    async with aclosing(sesiones()) as primera, aclosing(sesiones()) as segunda:
        la_que_tiene = await anext(primera)
        la_que_espera = await anext(segunda)
        await la_que_tiene.execute(candado, clave)
        await la_que_espera.execute(text("SET LOCAL lock_timeout = '200ms'"))

        with pytest.raises(DBAPIError) as error:
            await la_que_espera.execute(candado, clave)
        await la_que_espera.rollback()
        await la_que_tiene.rollback()

    assert "lock timeout" in str(error.value)
    assert "token-secreto-123" not in str(error.value)
