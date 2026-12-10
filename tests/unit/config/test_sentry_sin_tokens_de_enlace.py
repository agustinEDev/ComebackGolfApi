"""
El token de un enlace de invitación va en la ruta (`/invite-links/{token}`, `/join`,
`/card`) y en la del front (`/i/{token}`, la que llega de Referer): no sale a Sentry ni
en los errores ni en las transacciones (ADR-066, CodeRabbit en #157).

Con el SDK de verdad y un transporte que guarda lo que se enviaría:

  T1 un error en GET /invite-links/{token}          -> URL, Referer y mensaje tapados
  T2 la transacción de POST /invite-links/{token}/join -> URL tapada
  T3 lo demás de la URL                               -> sigue (ruta y sufijo)
"""

import json
import logging

import sentry_sdk
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.unit.config.test_sentry_sin_cuerpos import sentry_de_verdad  # noqa: F401

TOKEN = "QUJDREVGR0hJSktM.c2VjcmV0b19kZWxfZW5sYWNl"


def _app() -> FastAPI:
    app = FastAPI()

    @app.get("/api/v1/invite-links/{token}")
    async def vista(token: str):
        logging.getLogger("prueba").error("fallo en /api/v1/invite-links/%s", token)
        return {"ok": True}

    @app.post("/api/v1/invite-links/{token}/join")
    async def entrar(token: str):
        return {"ok": True}

    return app


def test_error_in_invite_link_route_goes_without_token(sentry_de_verdad):  # noqa: F811
    """
    Given: Un error registrado en GET /invite-links/{token}, con Referer de /i/{token}
    When: Sentry lo envía
    Then: El token no sale en ninguna parte; la URL lleva la ruta tapada (T1, T3)
    """
    TestClient(_app()).get(
        f"/api/v1/invite-links/{TOKEN}",
        headers={"Referer": f"https://www.comebackgolf.com/i/{TOKEN}"},
    )
    sentry_sdk.flush()

    errores = [e for e in sentry_de_verdad if e.get("type") != "transaction"]
    assert errores, "el error tenía que llegar"
    assert TOKEN not in json.dumps(sentry_de_verdad)
    assert errores[0]["request"]["url"].endswith("/api/v1/invite-links/[token]")
    assert errores[0]["request"]["headers"]["referer"] == "https://www.comebackgolf.com/i/[token]"


def test_join_transaction_goes_without_token(sentry_de_verdad):  # noqa: F811
    """
    Given: POST /invite-links/{token}/join sin error (solo la transacción)
    When: Sentry envía la transacción
    Then: Su URL lleva el token tapado y conserva `/join` (T2, T3)
    """
    TestClient(_app()).post(f"/api/v1/invite-links/{TOKEN}/join")
    sentry_sdk.flush()

    (transaccion,) = [e for e in sentry_de_verdad if e.get("type") == "transaction"]
    assert TOKEN not in json.dumps(transaccion)
    assert transaccion["request"]["url"].endswith("/api/v1/invite-links/[token]/join")
