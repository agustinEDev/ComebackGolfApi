"""
La dirección de retorno de Google cuando se entra desde la app de las tiendas (ADR-058).

Dentro de la app, Google se abre en el navegador del sistema y la vuelta entra en la app
por un App Link. Esa dirección tiene que ser SOLO de la app: si fuera la de la web,
Android entregaría a la app también las vueltas de quien entra desde el navegador. La
app pide el código con `/auth/google/app-callback`, y Google exige en el canje la misma
dirección con la que se pidió.

    #   from_app | GOOGLE_REDIRECT_URI                 | redirect_uri que va a Google
    ----|----------|-------------------------------------|----------------------------------
    R1  no / nada | la del sitio                       | esa, como hasta ahora
    R2  sí        | una                                | su origen + /auth/google/app-callback
    R3  sí        | dos, por cada host                 | la de la app de ese sitio
    R4  sí        | con puerto, consulta o fragmento   | esquema, host y puerto; ruta fija
    R5  sí        | vacía, o ilegible (desarrollo)     | no revienta
    R8  la ruta de la app es fija: nada de lo que mande el cliente entra en ella
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.config.settings import settings
from src.modules.user.infrastructure.external.google_oauth_service import (
    HTTP_OK,
    VUELTA_DE_LA_APP,
    GoogleOAuthService,
)
from src.shared.infrastructure.http.dominio_de_las_cookies import DominioDeLasCookies

VIEJA = "https://www.antiguo.example/auth/google/callback"
NUEVA = "https://www.comebackgolf.com/auth/google/callback"
DOMINIOS = ".antiguo.example,.comebackgolf.com"
CLIENTE = "src.modules.user.infrastructure.external.google_oauth_service.httpx.AsyncClient"


def _cliente() -> AsyncMock:
    """Un httpx falso: token y userinfo buenos."""
    token = MagicMock(status_code=HTTP_OK, text="{}")
    token.json.return_value = {"access_token": "ya29.token"}
    userinfo = MagicMock(status_code=HTTP_OK)
    userinfo.json.return_value = {
        "sub": "google-1",
        "email": "ana@gmail.com",
        "email_verified": True,
        "given_name": "Ana",
        "family_name": "Lopez",
    }
    cliente = AsyncMock()
    cliente.post.return_value = token
    cliente.get.return_value = userinfo
    cliente.__aenter__ = AsyncMock(return_value=cliente)
    cliente.__aexit__ = AsyncMock(return_value=None)
    return cliente


async def _redirect_que_va_a_google(host: str, **canje) -> str | None:
    """Canjea un código llegando por ese host y devuelve la redirect_uri enviada."""
    cliente = _cliente()

    async def aplicacion(scope, receive, send):
        with patch(CLIENTE, return_value=cliente):
            await GoogleOAuthService().exchange_code_for_user_info("code", "v" * 43, **canje)

    scope = {"type": "http", "headers": [(b"host", host.encode())]}
    await DominioDeLasCookies(aplicacion)(scope, None, None)
    return cliente.post.call_args.kwargs["data"]["redirect_uri"]


@pytest.fixture
def configura(monkeypatch):
    def _configura(retornos: str, dominios: str | None = DOMINIOS) -> None:
        monkeypatch.setattr(settings, "GOOGLE_REDIRECT_URI", retornos)
        if dominios is None:
            monkeypatch.delenv("COOKIE_DOMAIN", raising=False)
        else:
            monkeypatch.setenv("COOKIE_DOMAIN", dominios)

    return _configura


def test_r8_la_ruta_de_la_app_es_esta_y_no_la_de_la_web():
    """
    Given: La ruta de vuelta de la app
    When: Se compara con la de la web
    Then: Es otra, la que reclama la app en su manifiesto
    """
    assert VUELTA_DE_LA_APP == "/auth/google/app-callback"


@pytest.mark.parametrize("canje", [{}, {"from_app": False}])
async def test_r1_sin_venir_de_la_app_va_la_del_sitio_como_siempre(configura, canje):
    """
    Given: Un canje que no viene de la app (el front de hoy no manda el campo)
    When: Se canjea el código
    Then: Va la dirección del sitio, tal cual está configurada
    """
    configura(f"{VIEJA},{NUEVA}")

    assert await _redirect_que_va_a_google("api.comebackgolf.com", **canje) == NUEVA


async def test_r2_desde_la_app_va_la_vuelta_de_la_app_del_mismo_sitio(configura):
    """
    Given: Una dirección de retorno configurada
    When: Se canjea un código pedido desde la app
    Then: Va el mismo sitio con la ruta de la app
    """
    configura(NUEVA)

    assert (
        await _redirect_que_va_a_google("api.comebackgolf.com", from_app=True)
        == "https://www.comebackgolf.com/auth/google/app-callback"
    )


async def test_r3_con_dos_sitios_va_la_de_la_app_de_cada_uno(configura):
    """
    Given: Dos direcciones de retorno, una por front
    When: Se canjea desde la app por cada host
    Then: Cada uno recibe la vuelta de la app de SU sitio
    """
    configura(f"{VIEJA},{NUEVA}")

    assert (
        await _redirect_que_va_a_google("api.comebackgolf.com", from_app=True)
        == "https://www.comebackgolf.com/auth/google/app-callback"
    )
    assert (
        await _redirect_que_va_a_google("api.antiguo.example", from_app=True)
        == "https://www.antiguo.example/auth/google/app-callback"
    )


@pytest.mark.parametrize(
    ("configurada", "esperada"),
    [
        (
            "http://localhost:5173/auth/google/callback",
            "http://localhost:5173/auth/google/app-callback",
        ),
        (
            "https://www.comebackgolf.com/auth/google/callback?x=1&y=2",
            "https://www.comebackgolf.com/auth/google/app-callback",
        ),
        (
            "https://www.comebackgolf.com/auth/google/callback#trozo",
            "https://www.comebackgolf.com/auth/google/app-callback",
        ),
        (
            "https://www.comebackgolf.com/otra/ruta/",
            "https://www.comebackgolf.com/auth/google/app-callback",
        ),
        (
            "https://www.comebackgolf.com",
            "https://www.comebackgolf.com/auth/google/app-callback",
        ),
    ],
)
async def test_r4_se_conservan_esquema_host_y_puerto_y_la_ruta_es_fija(
    configura, configurada, esperada
):
    """
    Given: Una dirección configurada con puerto, consulta, fragmento u otra ruta
    When: Se canjea desde la app
    Then: Del sitio quedan esquema, host y puerto; la ruta es la de la app, sin consulta
    """
    configura(configurada, dominios=None)

    assert await _redirect_que_va_a_google("localhost:8000", from_app=True) == esperada


async def test_r5_sin_direccion_configurada_no_revienta(configura):
    """
    Given: GOOGLE_REDIRECT_URI vacío
    When: Se canjea desde la app
    Then: No lanza: no hay dirección que mandar, como sin venir de la app
    """
    configura("")

    assert await _redirect_que_va_a_google("api.comebackgolf.com", from_app=True) is None
    assert await _redirect_que_va_a_google("api.comebackgolf.com") is None


@pytest.mark.parametrize(
    "ilegible",
    [
        "http://[::1/cb",
        "no-es-una-url",
        "/solo/una/ruta",
        # Con esquema y sin host, y con host y sin esquema: hacen falta los dos
        "https:///auth/google/callback",
        "//www.comebackgolf.com/auth/google/callback",
    ],
)
async def test_r5_una_direccion_ilegible_en_desarrollo_no_revienta_el_canje(configura, ilegible):
    """
    Given: En desarrollo (no se valida al arrancar), una dirección que no es una URL
    When: Se canjea desde la app
    Then: No lanza, y no se inventa un sitio: va lo configurado, que Google rechazará
    """
    configura(ilegible, dominios=None)

    assert await _redirect_que_va_a_google("localhost:8000", from_app=True) == ilegible
