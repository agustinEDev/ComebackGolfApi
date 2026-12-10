"""
La tarjeta de WhatsApp de un enlace (ADR-066): Open Graph, todo escapado y sin script.

| Caso | Situación                                | Resultado                                     |
|------|------------------------------------------|-----------------------------------------------|
| C1   | Un torneo                                | og:title «Agustín te invita a Copa», og:      |
|      |                                          | description «Sáb 20 dic · La Reserva», imagen |
|      |                                          | de marca y og:url                             |
| C2   | Nombres con HTML                         | Escapados, sin etiquetas nuevas               |
| C3   | Sin vista (token malo)                   | La genérica de Comeback Golf                  |
| C4   | Una partida sin nombre                   | «te invita a una partida en <campo>»          |
"""

from datetime import date

from src.modules.invite_link.application.dto.invite_link_dto import InviteLinkPreviewDTO
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.invite_link.infrastructure.api.v1.tarjeta_de_whatsapp import tarjeta

SITIO = "https://www.comebackgolf.com"
URL = f"{SITIO}/i/abc.def"
IMAGEN = f"{SITIO}/images/compartir/comebackgolf-1200x630.png"


def _vista(**cambios) -> InviteLinkPreviewDTO:
    datos = {
        "target_kind": InviteTargetKind.COMPETITION,
        "inviter_name": "Agustín",
        "target_name": "Copa de Invierno",
        "date": date(2026, 12, 19),
        "course_name": "La Reserva",
        "format": "STABLEFORD",
        "free_places": 4,
        "state": "OPEN",
        "token": "abc.def",
    }
    return InviteLinkPreviewDTO(**{**datos, **cambios})


def test_card_for_tournament_has_open_graph_tags():
    """
    Given: un enlace a un torneo
    When: se pinta su tarjeta
    Then: título, descripción con el día y el campo, la imagen de marca y la dirección
    """
    html = tarjeta(_vista(), URL, SITIO)

    assert '<meta property="og:title" content="Agustín te invita a Copa de Invierno">' in html
    assert '<meta property="og:description" content="Sáb 19 dic · La Reserva">' in html
    assert f'<meta property="og:image" content="{IMAGEN}">' in html
    assert f'<meta property="og:url" content="{URL}">' in html
    assert "<script" not in html.lower()


def test_card_escapes_names_with_html():
    """
    Given: un torneo y un nombre con HTML y comillas
    When: se pinta la tarjeta
    Then: van escapados: ni etiquetas nuevas ni atributos rotos
    """
    html = tarjeta(
        _vista(target_name='<script>alert(1)</script>"x', inviter_name="<b>Ana</b>"),
        URL,
        SITIO,
    )

    assert "<script" not in html.lower()
    assert "<b>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;&quot;x" in html


def test_card_without_preview_is_generic():
    """
    Given: un token malo (sin vista)
    When: se pinta la tarjeta
    Then: la genérica de Comeback Golf, sin nada del enlace
    """
    html = tarjeta(None, f"{SITIO}/", SITIO)

    assert '<meta property="og:title" content="Comeback Golf">' in html
    assert "te invita" not in html


def test_card_for_unnamed_match_uses_course():
    """
    Given: una partida rápida sin nombre
    When: se pinta la tarjeta
    Then: «Agustín te invita a una partida en La Reserva»
    """
    html = tarjeta(_vista(target_kind=InviteTargetKind.QUICK_MATCH, target_name=None), URL, SITIO)

    assert 'content="Agustín te invita a una partida en La Reserva"' in html


def test_card_image_comes_from_the_site():
    """
    Given: otro sitio principal (la primera de FRONTEND_URL, el día de la migración)
    When: se pinta la tarjeta
    Then: la imagen sale de ese sitio, no fija
    """
    html = tarjeta(_vista(), "https://www.otro.example/i/x.y", "https://www.otro.example/")

    assert 'content="https://www.otro.example/images/compartir/comebackgolf-1200x630.png"' in html
