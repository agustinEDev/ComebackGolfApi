"""
Seguridad de `PATCH /users/me/preferences` (ADR-064).

- Sin token CSRF, la escritura se rechaza (403); con él, pasa.
- Pasado su límite (20 por minuto por usuario), 429.
- La zona horaria (dice dónde vive alguien) no se escribe en ningún log, ni al guardarla
  ni al rechazarla, ni vuelve en un 422.
"""

import logging
import os
from pathlib import Path

import pytest
from fastapi import status
from httpx import AsyncClient

from src.config.csrf_config import CSRF_COOKIE_NAME, CSRF_HEADER_NAME
from src.shared.infrastructure.logging.security_logger import get_security_logger

pytestmark = pytest.mark.asyncio

RUTA = "/api/v1/users/me/preferences"
PASS = "SecurePassword123!"
ZONA = "Pacific/Chatham"
ZONA_QUE_NO_EXISTE = "Calle/Mayor_12_Madrid"


@pytest.fixture(scope="module", autouse=True)
def con_csrf():
    """La validación CSRF encendida para este módulo (como `test_csrf_protection`)."""
    antes = os.environ.get("TEST_CSRF")
    os.environ["TEST_CSRF"] = "true"
    yield
    if antes is None:
        os.environ.pop("TEST_CSRF", None)
    else:
        os.environ["TEST_CSRF"] = antes


async def _entra(client: AsyncClient, email: str) -> str:
    """Registra y entra; devuelve su token CSRF firmado."""
    alta = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": PASS,
            "first_name": "Prefe",
            "last_name": "Rencias",
            "accept_terms": True,
            "language": "en",
        },
    )
    assert alta.status_code == status.HTTP_201_CREATED, alta.text
    login = await client.post("/api/v1/auth/login", json={"email": email, "password": PASS})
    assert login.status_code == status.HTTP_200_OK, login.text
    return login.json()["csrf_token"]


async def test_patch_preferences_without_csrf_is_rejected(client: AsyncClient):
    """
    Given: Una sesión sin token CSRF en la petición
    When: PATCH de las preferencias
    Then: 403 CSRF
    """
    await _entra(client, "pref_csrf_no@example.com")
    client.cookies.delete(CSRF_COOKIE_NAME)

    r = await client.patch(RUTA, json={"time_zone": ZONA})

    assert r.status_code == status.HTTP_403_FORBIDDEN, r.text
    assert r.json().get("error_code") == "CSRF_VALIDATION_FAILED"


async def test_patch_preferences_with_csrf_passes(client: AsyncClient):
    """
    Given: Una sesión con su token CSRF firmado
    When: PATCH de las preferencias
    Then: 200 con lo guardado
    """
    csrf = await _entra(client, "pref_csrf_ok@example.com")
    client.cookies.set(CSRF_COOKIE_NAME, csrf)

    r = await client.patch(RUTA, json={"time_zone": ZONA}, headers={CSRF_HEADER_NAME: csrf})

    assert r.status_code == status.HTTP_200_OK, r.text
    assert r.json() == {"language": "en", "time_zone": ZONA}


async def test_time_zone_is_never_logged_nor_echoed(client: AsyncClient, caplog, capsys):
    """
    Given: Una cuenta con CSRF
    When: Guarda una zona y manda otra que no existe
    Then: Ni el log normal ni el de auditoría de seguridad llevan ninguna de las dos, y el
          422 no repite la que no existe
    """
    caplog.set_level(logging.DEBUG)
    audit = get_security_logger()
    capsys.readouterr()
    csrf = await _entra(client, "pref_log@example.com")
    client.cookies.set(CSRF_COOKIE_NAME, csrf)
    cabeceras = {CSRF_HEADER_NAME: csrf}

    bien = await client.patch(RUTA, json={"time_zone": ZONA}, headers=cabeceras)
    mal = await client.patch(RUTA, json={"time_zone": ZONA_QUE_NO_EXISTE}, headers=cabeceras)

    assert bien.status_code == status.HTTP_200_OK, bien.text
    assert mal.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, mal.text
    assert ZONA_QUE_NO_EXISTE not in mal.text
    audit.vacia()
    auditoria = (Path(audit.log_dir) / audit.log_file).read_text() + capsys.readouterr().out
    for zona in (ZONA, ZONA_QUE_NO_EXISTE):
        assert zona not in caplog.text
        assert zona not in auditoria


async def test_patch_preferences_over_its_limit_is_429(client: AsyncClient):
    """
    Given: Una sesión con CSRF (el limitador, encendido y a cero como en cada test)
    When: 21 PATCH seguidos en el mismo minuto
    Then: Los 20 primeros, 200; el 21, 429
    """
    csrf = await _entra(client, "pref_limite@example.com")
    client.cookies.set(CSRF_COOKIE_NAME, csrf)
    cabeceras = {CSRF_HEADER_NAME: csrf}

    estados = [
        (await client.patch(RUTA, json={"language": "es"}, headers=cabeceras)).status_code
        for _ in range(21)
    ]

    assert estados[:20] == [status.HTTP_200_OK] * 20
    assert estados[20] == status.HTTP_429_TOO_MANY_REQUESTS
