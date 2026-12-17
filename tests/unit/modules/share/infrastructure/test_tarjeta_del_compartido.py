"""
La tarjeta que pintan WhatsApp y los demás robots con el enlace /c/ (ADR-068, bloque E).

| Caso | Situación                                         | Resultado                             |
|------|---------------------------------------------------|---------------------------------------|
| E1   | Compartido vivo                                   | og:title, og:description, og:image    |
| E2   | Sin ficha (GONE, malo, largo)                     | La genérica, con la imagen de marca   |
| E3   | Textos con `<script>` y comillas                  | Escapados                             |
| E1   | Imagen: Host de un dominio de la web o localhost  | La URL absoluta de esta API           |
| E3   | Imagen: Host ajeno (cabecera falsificada)         | Ninguna: la de marca                  |
"""

import pytest

from src.modules.share.application.dto.share_dto import (
    EstadoDelCompartido,
    PublicShareResponseDTO,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.share.infrastructure.api.v1.tarjeta_del_compartido import (
    imagen_absoluta,
    tarjeta,
)

SITIO = "https://www.comebackgolf.com"
URL = f"{SITIO}/c/{'R' * 32}"
IMAGEN = f"https://api.comebackgolf.com/api/v1/shares/{'R' * 32}/image/v1/dark.png"


def _ficha(**cambios) -> PublicShareResponseDTO:
    datos = {
        "state": EstadoDelCompartido.OK,
        "kind": ShareKind.STANDINGS,
        "scope": ShareScope.OVERALL,
        "theme": Theme.DARK,
        "language": "es",
        "label": "Clasificación general",
        "chip": "En juego · 13:40",
        "title": "Copa de Invierno",
        "headline": "Agustín te ha compartido la clasificación general de Copa de Invierno",
        "image_path": "/x.png",
    } | cambios
    return PublicShareResponseDTO(**datos)


def test_e1_card_of_a_live_share_has_its_open_graph_tags():
    """
    Given: un compartido vivo y la URL absoluta de su imagen
    When: se compone la tarjeta
    Then: título (el titular), descripción (etiqueta · chip), imagen 1200x630 y URL
    """
    html = tarjeta(_ficha(), URL, IMAGEN, SITIO)

    assert '<meta property="og:title" content="Agustín te ha compartido la clasificación' in html
    assert 'content="Clasificación general · En juego · 13:40"' in html
    assert f'<meta property="og:image" content="{IMAGEN}">' in html
    assert '<meta property="og:image:width" content="1200">' in html
    assert f'<meta property="og:url" content="{URL}">' in html
    assert '<meta name="robots" content="noindex">' in html
    assert "<script" not in html


@pytest.mark.parametrize("ficha", [None, PublicShareResponseDTO(state=EstadoDelCompartido.GONE)])
def test_e2_card_without_a_live_share_is_the_generic_one(ficha):
    """
    Given: un compartido que ya no existe, o ninguno
    When: se compone la tarjeta
    Then: la genérica de Comeback Golf, con la imagen de marca de la web y su portada
    """
    html = tarjeta(ficha, URL, IMAGEN, SITIO)

    assert "<title>Comeback Golf</title>" in html
    assert f'content="{SITIO}/images/compartir/comebackgolf-1200x630.png"' in html
    assert f'<meta property="og:url" content="{SITIO}/">' in html
    assert "R" * 32 not in html


def test_e2_card_without_an_api_image_uses_the_brand_one():
    """
    Given: un compartido vivo, pero sin URL absoluta de imagen (Host no fiable)
    When: se compone
    Then: sus textos con la imagen de marca
    """
    html = tarjeta(_ficha(), URL, None, SITIO)

    assert "Copa de Invierno" in html
    assert "comebackgolf-1200x630.png" in html


def test_e3_card_escapes_every_text():
    """
    Given: textos con etiquetas y comillas
    When: se compone
    Then: todo escapado
    """
    raro = '"><script>alert(1)</script>'
    html = tarjeta(_ficha(headline=raro, label=raro, chip=raro), URL, IMAGEN, SITIO)

    assert "<script>" not in html
    assert "&lt;script&gt;" in html and "&quot;&gt;" in html


@pytest.mark.parametrize(
    ("host", "base", "esperada"),
    [
        ("api.comebackgolf.com", "https://api.comebackgolf.com/", "https://api.comebackgolf.com/x"),
        (
            "API.ComebackGolf.com:443",
            "https://API.ComebackGolf.com:443/",
            "https://API.ComebackGolf.com:443/x",
        ),
        ("localhost:8000", "http://localhost:8000/", "http://localhost:8000/x"),
        ("127.0.0.1:8000", "http://127.0.0.1:8000/", "http://127.0.0.1:8000/x"),
        ("evil.example", "https://evil.example/", None),
        ("comebackgolf.com.evil.example", "https://comebackgolf.com.evil.example/", None),
        # Acabar como el dominio no basta: tiene que ser él o un subdominio suyo
        ("evilcomebackgolf.com", "https://evilcomebackgolf.com/", None),
        # Con algo que no es un nombre de host dentro (barra, arroba): ni se compara
        ("evil.com\\@api.comebackgolf.com", "https://evil.com/", None),
        ("evil.com@api.comebackgolf.com", "https://evil.com/", None),
        ("api.comebackgolf.com:443:1", "https://api.comebackgolf.com/", None),
        (None, "https://api.comebackgolf.com/", None),
    ],
)
def test_e1_e3_absolute_image_only_for_a_trusted_host(host, base, esperada):
    """
    Given: el Host de la petición de la tarjeta y los dominios de la web
    When: se construye la URL absoluta de la imagen
    Then: solo si el Host es de uno de ellos (o local); si no, ninguna
    """
    permitidos = [".comebackgolf.com", ".otro-dominio.com"]
    assert imagen_absoluta(base, host, "/x", permitidos) == esperada


@pytest.mark.parametrize(("datos", "largo"), [(None, None), (b"png-de-7", "8")])
def test_d8_head_has_no_length_cold_and_the_get_length_when_painted(datos, largo):
    """
    Given: un HEAD de la imagen, sin pintar o ya pintada
    When: se compone la respuesta
    Then: sin cuerpo; en frío, sin `Content-Length`; pintada, el largo del GET
    """
    from src.modules.share.infrastructure.api.v1.share_routes import _cabeza

    respuesta = _cabeza(datos, {"Cache-Control": "public"})

    assert respuesta.body == b""
    assert respuesta.headers.get("content-length") == largo
    assert respuesta.headers["cache-control"] == "public"
