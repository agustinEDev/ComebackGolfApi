"""
El token de un enlace de invitación no queda en el log de acceso de Uvicorn (ADR-066,
CodeRabbit en #157): un filtro sobre `uvicorn.access` reescribe la ruta y el log sigue.

  A1 GET /api/v1/invite-links/{token}            -> /api/v1/invite-links/[token]
  A2 POST .../{token}/join y GET .../{token}/card -> el sufijo sigue
  A3 con query (?x=1)                             -> la query sigue
  A4 otra ruta (/api/v1/users/me)                 -> igual
  A5 instalarlo dos veces                         -> un solo filtro
"""

import logging

import pytest

from src.shared.infrastructure.http.rutas_con_token_tapado import (
    TapaLosTokensDelLogDeAcceso,
    instala_en_el_log_de_acceso,
    tapa_los_tokens,
)

TOKEN = "QUJDREVGR0hJSktM.c2VjcmV0b19kZWxfZW5sYWNl"
REF = "c2VjcmV0b19kZWxfY29tcGFydGlkb18x"


def _registro(ruta: str) -> logging.LogRecord:
    """Un registro como los de Uvicorn: el mensaje con %s y la ruta en sus argumentos."""
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4:5", "GET", ruta, "1.1", 200),
        None,
    )


@pytest.mark.parametrize(
    ("ruta", "tapada"),
    [
        (f"/api/v1/invite-links/{TOKEN}", "/api/v1/invite-links/[token]"),
        (f"/api/v1/invite-links/{TOKEN}/join", "/api/v1/invite-links/[token]/join"),
        # Ocupar un hueco reservado (ADR-066)
        (f"/api/v1/invite-links/{TOKEN}/claim", "/api/v1/invite-links/[token]/claim"),
        (f"/api/v1/invite-links/{TOKEN}/card", "/api/v1/invite-links/[token]/card"),
        (f"/api/v1/invite-links/{TOKEN}?x=1", "/api/v1/invite-links/[token]?x=1"),
        ("/api/v1/users/me", "/api/v1/users/me"),
        ("/api/v1/invite-links", "/api/v1/invite-links"),
        # A29: la referencia de un compartido (ADR-069), en la ficha, la tarjeta y la imagen
        (f"/api/v1/shares/{REF}", "/api/v1/shares/[token]"),
        (f"/api/v1/shares/{REF}/card", "/api/v1/shares/[token]/card"),
        (f"/api/v1/shares/{REF}/image/v1/dark.png", "/api/v1/shares/[token]/image/v1/dark.png"),
        ("/api/v1/shares", "/api/v1/shares"),
        # Con letras en porcentaje: la misma ruta para el servidor, también tapada
        (f"/api/v1/%73hares/{REF}/card", "/api/v1/%73hares/[token]/card"),
        (f"/api/v1/SH%41RES/{REF}", "/api/v1/SH%41RES/[token]"),
        (f"/api/v1/%69nvite-links/{TOKEN}/join", "/api/v1/%69nvite-links/[token]/join"),
        (f"/api/v1/shares/{REF}/image/v1/dark.png", "/api/v1/shares/[token]/image/v1/dark.png"),
    ],
)
def test_access_log_filter_with_invite_route_hides_token(ruta, tapada):
    """
    Given: Un registro del log de acceso con esa ruta
    When: Pasa por el filtro
    Then: Sale, con el token tapado y lo demás igual (A1-A4)
    """
    registro = _registro(ruta)

    assert TapaLosTokensDelLogDeAcceso().filter(registro) is True

    assert registro.getMessage() == f'1.2.3.4:5 - "GET {tapada} HTTP/1.1" 200'


def test_front_link_with_token_is_hidden():
    """Given: La dirección del front /i/{token} When: Se tapa Then: Sin el token."""
    assert tapa_los_tokens(f"https://www.comebackgolf.com/i/{TOKEN}") == (
        "https://www.comebackgolf.com/i/[token]"
    )


def test_a29_front_pages_with_percent_encoded_letters_are_hidden():
    """Given: /%63/{ref} y /%49/{token} en el front When: Se tapa Then: Sin el token."""
    assert tapa_los_tokens(f"https://www.comebackgolf.com/%63/{REF}") == (
        "https://www.comebackgolf.com/%63/[token]"
    )
    assert tapa_los_tokens(f"https://www.comebackgolf.com/%49/{TOKEN}") == (
        "https://www.comebackgolf.com/%49/[token]"
    )


def test_a29_front_share_page_with_reference_is_hidden():
    """Given: La página del front /c/{ref} (ADR-069) When: Se tapa Then: Sin la referencia."""
    assert tapa_los_tokens(f"https://www.comebackgolf.com/c/{REF}") == (
        "https://www.comebackgolf.com/c/[token]"
    )


def test_hiding_non_text_returns_it_unchanged():
    """Given: Algo que no es texto When: Se tapa Then: Igual."""
    assert tapa_los_tokens(200) == 200


def test_install_twice_keeps_one_filter_on_uvicorn_access():
    """
    Given: El logger `uvicorn.access`
    When: Se instala el filtro dos veces
    Then: Lleva uno solo, y el log sigue encendido (A5)
    """
    logger = logging.getLogger("uvicorn.access")
    antes = list(logger.filters)
    try:
        instala_en_el_log_de_acceso()
        instala_en_el_log_de_acceso()

        propios = [f for f in logger.filters if isinstance(f, TapaLosTokensDelLogDeAcceso)]
        assert len(propios) == 1
        assert not logger.disabled
    finally:
        logger.filters = antes


def test_app_import_installs_access_log_filter():
    """Given: La app (main) When: Se importa Then: `uvicorn.access` lleva el filtro."""
    import main  # noqa: F401

    logger = logging.getLogger("uvicorn.access")
    assert any(isinstance(f, TapaLosTokensDelLogDeAcceso) for f in logger.filters)


def test_unhandled_error_log_with_invite_route_hides_token(caplog):
    """
    Given: Una ruta de enlace que falla sin control
    When: El middleware lo registra
    Then: La línea lleva la ruta con el token tapado
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.shared.infrastructure.http.unhandled_error_middleware import (
        UnhandledErrorMiddleware,
    )

    app = FastAPI()
    app.add_middleware(UnhandledErrorMiddleware)

    @app.get("/api/v1/invite-links/{token}")
    async def falla(token: str):
        raise RuntimeError("fallo")

    caplog.set_level(logging.ERROR)
    TestClient(app, raise_server_exceptions=False).get(f"/api/v1/invite-links/{TOKEN}")

    lineas = [r.getMessage() for r in caplog.records]
    assert any("/api/v1/invite-links/[token]" in linea for linea in lineas), lineas
    assert all(TOKEN not in linea for linea in lineas)
