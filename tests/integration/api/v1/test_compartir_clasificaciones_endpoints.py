"""
Compartir una clasificación por WhatsApp, de punta a punta sobre PostgreSQL (ADR-068).

| Caso | Situación                                              | Resultado                              |
|------|--------------------------------------------------------|----------------------------------------|
| A1   | Sin sesión                                             | 401                                    |
| A5   | General de una Ryder en juego                          | 201, /c/<32>, las dos imágenes, texto  |
| A7   | Privada de otro que no ve                              | 404 SHARE_TARGET_NOT_FOUND             |
| A8   | Torneo que no existe                                   | El mismo 404                           |
| A9   | Torneo sin empezar                                     | 409 SHARE_NOT_AVAILABLE NOT_STARTED    |
| A10  | Organizador que no juega, Medal                        | 201                                    |
| A11  | Franja de stroke play                                  | 201                                    |
| A14  | Partido que no existe                                  | 404                                    |
| A24  | Campo de más en el cuerpo                              | 422                                    |
| C1   | Ficha sin sesión                                       | OK, sin `open_path`                    |
| C2   | Ficha con sesión                                       | Con `open_path`                        |
| C3   | Torneo borrado                                         | GONE; la imagen, 404 sin caché         |
| C5   | Referencia que no existe / larga / mala                | 404 SHARE_NOT_FOUND                    |
| D1   | Imagen clara y oscura                                  | PNG 1200x630 con sus cabeceras         |
| D8   | HEAD                                                   | 200                                    |
| D9   | Tema o versión desconocidos                            | 404 sin caché                          |
| E1   | Tarjeta de uno vivo                                    | Open Graph con la imagen de la API     |
| E2   | Tarjeta de una referencia mala                         | La genérica                            |
| E3   | Tarjeta con un Host ajeno                              | Imagen de marca                        |
"""

import io
import uuid
from datetime import timedelta

import pytest
from httpx import AsyncClient
from PIL import Image

from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.conftest import (
    add_one_session,
    create_authenticated_user,
    create_competition,
    set_auth_cookies,
    sql_en_la_bd_de_test,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

CLAVE = "P@ssw0rd123!"
SHARES = "/api/v1/shares"


async def _persona(client: AsyncClient, nombre: str) -> dict:
    return await create_authenticated_user(
        client, f"comp_{nombre.lower()}_{uuid.uuid4().hex[:6]}@test.com", CLAVE, nombre, "Prueba"
    )


async def _torneo(client: AsyncClient, creador: dict, medal: bool = False, privado=False) -> dict:
    """Un torneo nuevo (Ryder o Medal) con una franja."""
    if medal:
        respuesta = await client.post(
            "/api/v1/handicaps/update",
            json={"user_id": creador["user"]["id"], "manual_handicap": 15.0},
            cookies=creador["cookies"],
        )
        assert respuesta.status_code == 200, respuesta.text
    inicio = ahora_utc_sin_zona().date() + timedelta(days=30)
    datos = {
        "name": "Copa de Invierno",
        "start_date": inicio.isoformat(),
        "end_date": inicio.isoformat(),
        "main_country": "ES",
        "play_mode": "HANDICAP",
        "visibility": "PRIVATE" if privado else "PUBLIC",
    }
    if medal:
        datos.update(tournament_type="MEDAL", stroke_play={"category_limits": [12.0]})
    competicion = await create_competition(client, creador["cookies"], datos)
    franja = await add_one_session(client, creador["cookies"], competicion)
    return {**competicion, "franja": franja["id"]}


async def _en_juego(competicion: dict) -> None:
    await sql_en_la_bd_de_test(
        "UPDATE competitions SET status = 'IN_PROGRESS' WHERE id = :id", id=competicion["id"]
    )


async def _comparte(client, persona, scope="OVERALL", target=None, **mas):
    set_auth_cookies(client, persona["cookies"])
    return await client.post(
        SHARES,
        json={"kind": "STANDINGS", "scope": scope, "target_id": target, "theme": "dark"} | mas,
    )


async def _compartido(client) -> tuple[dict, dict, str]:
    """Una Ryder pública en juego compartida por su organizador: (organizador, torneo, ref)."""
    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana)
    await _en_juego(torneo)
    respuesta = await _comparte(client, ana, target=torneo["id"])
    assert respuesta.status_code == 201, respuesta.text
    return ana, torneo, respuesta.json()["url"].rsplit("/c/", 1)[1]


async def test_a1_share_without_session_is_401(client: AsyncClient):
    """Given: sin sesión When: se comparte Then: 401."""
    respuesta = await client.post(
        SHARES,
        json={
            "kind": "STANDINGS",
            "scope": "OVERALL",
            "target_id": str(uuid.uuid4()),
            "theme": "light",
        },
    )

    assert respuesta.status_code == 401, respuesta.text


async def test_a5_share_live_ryder_overall_returns_link_images_and_text(client: AsyncClient):
    """
    Given: una Ryder pública en juego
    When: su organizador la comparte
    Then: 201 con la página /c/ de la web, las rutas de las dos imágenes y el mensaje
    """
    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana)
    await _en_juego(torneo)

    respuesta = await _comparte(client, ana, target=torneo["id"], language="es-ES")

    assert respuesta.status_code == 201, respuesta.text
    cuerpo = respuesta.json()
    referencia = cuerpo["url"].rsplit("/c/", 1)[1]
    assert len(referencia) == 32
    assert cuerpo["image_paths"]["dark"] == f"{SHARES}/{referencia}/image/v1/dark.png"
    assert "Copa de Invierno" in cuerpo["text"]
    guardado = await sql_en_la_bd_de_test(
        "SELECT fingerprint, theme, language FROM shares WHERE shared_by = :u",
        u=ana["user"]["id"],
    )
    (fila,) = guardado.all()
    assert referencia not in fila.fingerprint
    assert (fila.theme, fila.language) == ("dark", "es")


async def test_a7_share_private_competition_of_someone_else_is_404(client: AsyncClient):
    """
    Given: una Ryder privada en juego
    When: la comparte alguien que no está en ella
    Then: 404 SHARE_TARGET_NOT_FOUND, sin decir si existe
    """
    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana, privado=True)
    await _en_juego(torneo)
    bea = await _persona(client, "Bea")

    respuesta = await _comparte(client, bea, target=torneo["id"])

    assert respuesta.status_code == 404, respuesta.text
    assert respuesta.json()["error_code"] == "SHARE_TARGET_NOT_FOUND"


@pytest.mark.parametrize("scope", ["OVERALL", "ROUND", "RYDER_MATCH"])
async def test_a8_a14_share_unknown_target_is_the_same_404(client: AsyncClient, scope):
    """Given: un destino que no existe When: se comparte Then: el mismo 404."""
    ana = await _persona(client, "Ana")

    respuesta = await _comparte(client, ana, scope=scope, target=str(uuid.uuid4()))

    assert respuesta.status_code == 404, respuesta.text
    assert respuesta.json()["error_code"] == "SHARE_TARGET_NOT_FOUND"


async def test_a9_share_not_started_is_409(client: AsyncClient):
    """Given: una Ryder en inscripciones When: se comparte Then: 409 NOT_STARTED."""
    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana)

    respuesta = await _comparte(client, ana, target=torneo["id"])

    assert respuesta.status_code == 409, respuesta.text
    assert respuesta.json()["error_code"] == "SHARE_NOT_AVAILABLE"
    assert respuesta.json()["reason"] == "NOT_STARTED"


@pytest.mark.parametrize("scope", ["OVERALL", "ROUND"])
async def test_a10_a11_share_medal_overall_or_round_without_playing(client: AsyncClient, scope):
    """
    Given: un Medal en juego cuyo organizador no juega
    When: comparte la general o la de la franja
    Then: 201
    """
    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana, medal=True)
    await _en_juego(torneo)
    destino = torneo["id"] if scope == "OVERALL" else torneo["franja"]

    respuesta = await _comparte(client, ana, scope=scope, target=destino)

    assert respuesta.status_code == 201, respuesta.text


async def test_a24_share_with_an_extra_field_is_422(client: AsyncClient):
    """Given: un campo que no existe en el cuerpo When: se comparte Then: 422."""
    ana = await _persona(client, "Ana")

    respuesta = await _comparte(client, ana, target=str(uuid.uuid4()), shared_by="otro")

    assert respuesta.status_code == 422, respuesta.text


async def test_c1_c2_public_share_with_and_without_session(client: AsyncClient):
    """
    Given: un compartido vivo
    When: se abre sin sesión y con ella
    Then: OK con sus textos; `open_path` solo con sesión
    """
    ana, torneo, referencia = await _compartido(client)

    client.cookies.clear()
    sin = await client.get(f"{SHARES}/{referencia}")
    set_auth_cookies(client, ana["cookies"])
    con = await client.get(f"{SHARES}/{referencia}")

    assert sin.status_code == 200, sin.text
    assert sin.json()["state"] == "OK"
    assert sin.json()["title"] == "Copa de Invierno"
    assert sin.json()["open_path"] is None
    assert con.json()["open_path"] == f"/competitions/{torneo['id']}"


async def test_c3_share_of_a_deleted_competition_is_gone(client: AsyncClient):
    """
    Given: un compartido cuyo torneo se borra
    When: se abre y se pide su imagen
    Then: GONE, la instantánea vaciada, y la imagen 404 sin caché
    """
    _, torneo, referencia = await _compartido(client)
    await sql_en_la_bd_de_test("DELETE FROM competitions WHERE id = :id", id=torneo["id"])
    client.cookies.clear()

    ficha = await client.get(f"{SHARES}/{referencia}")
    imagen = await client.get(f"{SHARES}/{referencia}/image/v1/light.png")

    assert ficha.json() == {**dict.fromkeys(ficha.json()), "state": "GONE"}
    assert imagen.status_code == 404
    assert imagen.headers["cache-control"] == "no-store"
    vaciada = await sql_en_la_bd_de_test("SELECT snapshot, gone_at FROM shares")
    assert all(f.snapshot is None and f.gone_at is not None for f in vaciada.all())


@pytest.mark.parametrize("referencia", ["A" * 32, "A" * 65, "corta", "A" * 31 + "."])
async def test_c5_c6_public_share_with_a_bad_reference_is_404(client: AsyncClient, referencia):
    """Given: una referencia que no existe, larga o mala When: se abre Then: 404."""
    respuesta = await client.get(f"{SHARES}/{referencia}")

    assert respuesta.status_code == 404, respuesta.text
    assert respuesta.json()["error_code"] == "SHARE_NOT_FOUND"


@pytest.mark.parametrize("tema", ["light", "dark"])
async def test_d1_image_is_an_immutable_png(client: AsyncClient, tema):
    """
    Given: un compartido vivo
    When: se pide su imagen sin sesión
    Then: PNG de 1200x630, inmutable, un día en Cloudflare, de cualquier origen
    """
    _, _, referencia = await _compartido(client)
    client.cookies.clear()

    respuesta = await client.get(f"{SHARES}/{referencia}/image/v1/{tema}.png")

    assert respuesta.status_code == 200
    assert respuesta.headers["content-type"] == "image/png"
    assert respuesta.headers["cache-control"] == (
        "public, max-age=31536000, s-maxage=86400, immutable"
    )
    assert respuesta.headers["cross-origin-resource-policy"] == "cross-origin"
    assert respuesta.headers["x-robots-tag"] == "noindex"
    assert Image.open(io.BytesIO(respuesta.content)).size == (1200, 630)


async def test_d8_head_of_the_image_is_200(client: AsyncClient):
    """Given: un compartido vivo When: HEAD de su imagen Then: 200 con su tipo."""
    _, _, referencia = await _compartido(client)

    respuesta = await client.head(f"{SHARES}/{referencia}/image/v1/dark.png")

    assert respuesta.status_code == 200
    assert respuesta.headers["content-type"] == "image/png"


@pytest.mark.parametrize("ruta", ["v1/sepia.png", "v2/dark.png", "v1/dark.jpg"])
async def test_d9_unknown_theme_or_version_is_404(client: AsyncClient, ruta):
    """Given: un tema, una versión o un formato que no existen When: se pide Then: 404."""
    _, _, referencia = await _compartido(client)

    respuesta = await client.get(f"{SHARES}/{referencia}/image/{ruta}")

    assert respuesta.status_code == 404


async def test_e1_card_of_a_live_share_points_to_the_api_image(client: AsyncClient):
    """
    Given: un compartido vivo
    When: un robot pide su tarjeta a la API
    Then: Open Graph sin script, con la imagen absoluta de esta API y la página /c/
    """
    _, _, referencia = await _compartido(client)

    # Como llega en local; en producción, `api.comebackgolf.com`, de un dominio de la web
    respuesta = await client.get(f"{SHARES}/{referencia}/card", headers={"Host": "localhost"})

    assert respuesta.status_code == 200
    assert respuesta.headers["cache-control"] == "no-store"
    html = respuesta.text
    assert "<script" not in html
    assert f"http://localhost{SHARES}/{referencia}/image/v1/dark.png" in html
    assert f"/c/{referencia}" in html
    assert "Copa de Invierno" in html


async def test_e2_card_of_a_bad_reference_is_the_generic_one(client: AsyncClient):
    """Given: una referencia que no existe When: se pide la tarjeta Then: 200, la genérica."""
    respuesta = await client.get(f"{SHARES}/{'B' * 32}/card")

    assert respuesta.status_code == 200
    assert "<title>Comeback Golf</title>" in respuesta.text


async def test_e3_card_with_a_foreign_host_uses_the_brand_image(client: AsyncClient):
    """
    Given: un compartido vivo
    When: se pide la tarjeta con una cabecera Host falsificada
    Then: la imagen de marca de la web, nunca una URL de ese host
    """
    _, _, referencia = await _compartido(client)

    respuesta = await client.get(f"{SHARES}/{referencia}/card", headers={"Host": "evil.example"})

    assert "evil.example" not in respuesta.text
    assert "comebackgolf-1200x630.png" in respuesta.text
