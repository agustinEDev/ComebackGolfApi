"""
Compartir una clasificación por WhatsApp, de punta a punta sobre PostgreSQL (ADR-069).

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

import asyncio
import io
import json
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
    inscrito_por_invitacion,
    set_auth_cookies,
    sql_en_la_bd_de_test,
)
from tests.integration.api.v1.test_equipos_formados_endpoints import _con_partidos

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
    assert cuerpo["image_paths"]["dark"] == f"{SHARES}/{referencia}/image/v2/dark.png"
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
async def test_a13_share_medal_without_anyone_placed_is_not_started(client: AsyncClient, scope):
    """
    Given: un Medal en juego (o su franja, SCHEDULED) donde nadie tiene puesto todavía
    When: su organizador comparte la general o la de la franja
    Then: 409 NOT_STARTED: no hay nada que enseñar
    """
    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana, medal=True)
    await _en_juego(torneo)
    destino = torneo["id"] if scope == "OVERALL" else torneo["franja"]

    respuesta = await _comparte(client, ana, scope=scope, target=destino)

    assert respuesta.status_code == 409, respuesta.text
    assert respuesta.json()["reason"] == "NOT_STARTED"


async def test_a24_share_with_an_extra_field_is_422(client: AsyncClient):
    """Given: un campo que no existe en el cuerpo When: se comparte Then: 422."""
    ana = await _persona(client, "Ana")

    respuesta = await _comparte(client, ana, target=str(uuid.uuid4()), shared_by="otro")

    assert respuesta.status_code == 422, respuesta.text
    assert respuesta.json()["error_code"] == "SHARE_NOT_SUPPORTED"
    assert "shared_by" not in respuesta.text and "otro" not in respuesta.text


@pytest.mark.parametrize("campo", ["theme", "kind", "scope"])
async def test_a24_unknown_theme_kind_or_scope_is_422_without_the_value(
    client: AsyncClient, campo: str
):
    """
    Given: un tema, tipo o alcance desconocidos (caso A24 del Kind)
    When: se comparte, con la app de verdad (CSRF, límites y sesión)
    Then: 422 SHARE_NOT_SUPPORTED, sin repetir lo enviado
    """
    ana = await _persona(client, "Ana")

    respuesta = await _comparte(client, ana, target=str(uuid.uuid4()), **{campo: "azulito<script>"})

    assert respuesta.status_code == 422, respuesta.text
    assert respuesta.json() == {
        "detail": "Eso no se puede compartir así.",
        "error_code": "SHARE_NOT_SUPPORTED",
    }
    assert "azulito" not in respuesta.text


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
    assert sin.json()["sharer_name"] == "Ana Prueba"
    assert sin.json()["open_path"] is None
    # La general abre la clasificación del torneo (#189)
    assert con.json()["open_path"] == f"/competitions/{torneo['id']}/leaderboard"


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
    imagen = await client.get(f"{SHARES}/{referencia}/image/v2/light.png")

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

    respuesta = await client.get(f"{SHARES}/{referencia}/image/v2/{tema}.png")

    assert respuesta.status_code == 200
    assert respuesta.headers["content-type"] == "image/png"
    assert respuesta.headers["cache-control"] == (
        "public, max-age=31536000, s-maxage=86400, immutable"
    )
    assert respuesta.headers["cross-origin-resource-policy"] == "cross-origin"
    assert respuesta.headers["x-robots-tag"] == "noindex"
    assert Image.open(io.BytesIO(respuesta.content)).size == (1200, 630)
    # La de la versión anterior (otra tipografía) ya no existe: nadie sirve la vieja
    vieja = await client.get(f"{SHARES}/{referencia}/image/v1/{tema}.png")
    assert vieja.status_code == 404


async def test_d8_head_of_the_image_is_200_and_never_paints(client: AsyncClient):
    """
    Given: un compartido vivo
    When: HEAD de su imagen antes y después de pedirla
    Then: 200 con su tipo y sin cuerpo; después, con su largo (sin pintar en el HEAD)
    """
    _, _, referencia = await _compartido(client)
    ruta = f"{SHARES}/{referencia}/image/v2/dark.png"

    antes = await client.head(ruta)
    imagen = await client.get(ruta)
    despues = await client.head(ruta)

    assert antes.status_code == 200 and antes.content == b""
    # En frío no dice un largo que no sabe (ni un 0 que sería mentira)
    assert "content-length" not in antes.headers
    assert antes.headers["content-type"] == "image/png"
    assert despues.headers["content-length"] == str(len(imagen.content))


async def test_d9_image_with_a_query_string_is_404(client: AsyncClient):
    """
    Given: un compartido vivo
    When: se pide su imagen con query string (cada una, otra entrada en Cloudflare)
    Then: 404 sin caché
    """
    _, _, referencia = await _compartido(client)

    respuesta = await client.get(f"{SHARES}/{referencia}/image/v2/dark.png?x=1")

    assert respuesta.status_code == 404
    assert respuesta.headers["cache-control"] == "no-store"


# La versión de ahora es la 2: ni la anterior ni una que aún no existe
@pytest.mark.parametrize("ruta", ["v2/sepia.png", "v1/dark.png", "v3/dark.png", "v2/dark.jpg"])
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
    assert f"http://localhost{SHARES}/{referencia}/image/v2/dark.png" in html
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


async def test_a2_sharer_name_is_the_alias_never_the_legal_name(client: AsyncClient):
    """
    Given: una organizadora con alias
    When: comparte
    Then: la ficha y el titular la nombran por su alias
    """
    ana = await _persona(client, "Ana")
    await sql_en_la_bd_de_test(
        "UPDATE users SET alias = 'Chuchi' WHERE id = :id", id=ana["user"]["id"]
    )
    torneo = await _torneo(client, ana)
    await _en_juego(torneo)
    referencia = (await _comparte(client, ana, target=torneo["id"])).json()["url"].rsplit("/c/")[1]

    ficha = (await client.get(f"{SHARES}/{referencia}")).json()

    assert ficha["sharer_name"] == "Chuchi"
    assert "Chuchi" in ficha["headline"] and "Prueba" not in ficha["headline"]


async def _ya_compartidos(torneo: dict, cuenta: dict, cuantos: int) -> None:
    """`cuantos` compartidos de esa cuenta en las últimas 24 h, escritos a mano."""
    await sql_en_la_bd_de_test(
        "INSERT INTO shares (id, fingerprint, kind, scope, target_id, shared_by, theme, "
        "language, time_zone, snapshot, player_ids, created_at) SELECT gen_random_uuid(), "
        "md5(i::text) || md5((i + 1000)::text), 'STANDINGS', 'OVERALL', CAST(:t AS uuid), :u, "
        "'dark', 'es', 'Europe/Madrid', CAST(:s AS jsonb), ARRAY[]::varchar[], "
        "timezone('UTC', now()) FROM generate_series(1, :n) AS i",
        t=torneo["id"],
        u=cuenta["user"]["id"],
        s=json.dumps({"version": 1}),
        n=cuantos,
    )


async def test_a28_two_at_once_at_the_limit_only_one_passes(client: AsyncClient):
    """
    Given: una cuenta con 199 compartidos en las últimas 24 h
    When: comparte dos veces a la vez
    Then: una 201 y otra 429 SHARE_LIMIT_REACHED: la cuota se cuenta con un cerrojo por cuenta
    """
    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana)
    await _en_juego(torneo)
    await _ya_compartidos(torneo, ana, 199)
    set_auth_cookies(client, ana["cookies"])
    cuerpo = {"kind": "STANDINGS", "scope": "OVERALL", "target_id": torneo["id"], "theme": "dark"}

    una, otra = await asyncio.gather(
        client.post(SHARES, json=cuerpo), client.post(SHARES, json=cuerpo)
    )

    assert sorted((una.status_code, otra.status_code)) == [201, 429], (una.text, otra.text)


async def test_a28_share_over_the_daily_budget_is_429(client: AsyncClient):
    """
    Given: una cuenta que ya compartió 200 veces en las últimas 24 h
    When: comparte otra
    Then: 429 SHARE_LIMIT_REACHED
    """
    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana)
    await _en_juego(torneo)
    await sql_en_la_bd_de_test(
        "INSERT INTO shares (id, fingerprint, kind, scope, target_id, shared_by, theme, "
        "language, time_zone, snapshot, player_ids, created_at) SELECT gen_random_uuid(), "
        "md5(i::text) || md5((i + 1000)::text), 'STANDINGS', 'OVERALL', CAST(:t AS uuid), :u, "
        "'dark', 'es', 'Europe/Madrid', CAST(:s AS jsonb), ARRAY[]::varchar[], "
        "timezone('UTC', now()) "
        "FROM generate_series(1, 200) AS i",
        t=torneo["id"],
        u=ana["user"]["id"],
        s=json.dumps({"version": 1}),
    )

    respuesta = await _comparte(client, ana, target=torneo["id"])

    assert respuesta.status_code == 429, respuesta.text
    assert respuesta.json()["error_code"] == "SHARE_LIMIT_REACHED"


async def test_a27_two_shares_at_once_give_two_links(client: AsyncClient):
    """
    Given: una Ryder en juego
    When: su organizadora comparte dos veces a la vez
    Then: dos 201 con dos enlaces distintos (la cuenta bloqueada los pone en fila)
    """
    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana)
    await _en_juego(torneo)
    set_auth_cookies(client, ana["cookies"])
    cuerpo = {"kind": "STANDINGS", "scope": "OVERALL", "target_id": torneo["id"], "theme": "dark"}

    una, otra = await asyncio.gather(
        client.post(SHARES, json=cuerpo), client.post(SHARES, json=cuerpo)
    )

    assert (una.status_code, otra.status_code) == (201, 201), (una.text, otra.text)
    assert una.json()["url"] != otra.json()["url"]


async def test_a7_share_private_round_by_outsider_pending_or_removed_is_404(client: AsyncClient):
    """
    Given: un Medal privado en juego, con una jugadora cuya solicitud está pendiente, otro
        al que el organizador quitó y una ajena
    When: cada uno comparte la franja (y el organizador)
    Then: los tres, 404 SHARE_TARGET_NOT_FOUND; el organizador pasa la puerta (409, nadie
        tiene puesto aún)
    """
    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana, medal=True, privado=True)
    pendiente, quitado, ajena = [await _persona(client, n) for n in ("Pia", "Quique", "Rita")]
    for jugador in (pendiente, quitado):
        await sql_en_la_bd_de_test(
            "UPDATE users SET gender = 'FEMALE', handicap = 10 WHERE id = :id",
            id=jugador["user"]["id"],
        )
    inscripcion_p = await inscrito_por_invitacion(client, ana["cookies"], torneo["id"], pendiente)
    await sql_en_la_bd_de_test(
        "UPDATE enrollments SET status = 'REQUESTED' WHERE id = :id",
        id=inscripcion_p["enrollment_id"],
    )
    inscripcion_q = await inscrito_por_invitacion(client, ana["cookies"], torneo["id"], quitado)
    set_auth_cookies(client, ana["cookies"])
    quitar = await client.post(f"/api/v1/enrollments/{inscripcion_q['enrollment_id']}/remove")
    assert quitar.status_code == 200, quitar.text
    await _en_juego(torneo)

    for persona in (pendiente, quitado, ajena):
        respuesta = await _comparte(client, persona, scope="ROUND", target=torneo["franja"])
        assert respuesta.status_code == 404, (persona["user"]["first_name"], respuesta.text)
    organizador = await _comparte(client, ana, scope="ROUND", target=torneo["franja"])
    assert organizador.status_code == 409, organizador.text


async def _partido_privado_terminado(client: AsyncClient) -> tuple[dict, str]:
    """Una Ryder privada en juego con un partido terminado 2&1: (montaje, id del partido)."""
    montaje = await _con_partidos(client)
    await sql_en_la_bd_de_test(
        "UPDATE competitions SET status = 'IN_PROGRESS', visibility = 'PRIVATE' WHERE id = :id",
        id=montaje["comp_id"],
    )
    fila = await sql_en_la_bd_de_test(
        "SELECT m.id FROM matches m JOIN rounds r ON r.id = m.round_id "
        "WHERE r.competition_id = :c ORDER BY m.match_number LIMIT 1",
        c=montaje["comp_id"],
    )
    partido = str(fila.scalar_one())
    await sql_en_la_bd_de_test(
        "UPDATE matches SET status = 'COMPLETED', result = CAST(:r AS json) WHERE id = :id",
        id=partido,
        r=json.dumps({"winner": "A", "score": "2&1"}),
    )
    return montaje, partido


async def test_a14_c3_ryder_match_private_pending_is_404_and_regenerated_is_gone(
    client: AsyncClient,
):
    """
    Given: un partido terminado de una Ryder privada en juego
    When: lo comparte quien solo tiene una solicitud pendiente, luego su organizador, y
        después el partido se borra (se regeneran los partidos)
    Then: el de la solicitud, 404; el organizador, 201; tras borrarlo, la ficha GONE
    """
    montaje, partido = await _partido_privado_terminado(client)
    # La solicitud que quedó pendiente, de una persona con sesión en el test
    pia = await _persona(client, "Pia")
    await sql_en_la_bd_de_test(
        "UPDATE enrollments SET user_id = :u WHERE id = :e",
        u=pia["user"]["id"],
        e=montaje["pedida"],
    )
    cuerpo = {"kind": "STANDINGS", "scope": "RYDER_MATCH", "target_id": partido, "theme": "light"}
    set_auth_cookies(client, pia["cookies"])
    assert (await client.post(SHARES, json=cuerpo)).status_code == 404

    set_auth_cookies(client, montaje["creador"]["cookies"])
    respuesta = await client.post(
        SHARES,
        json={"kind": "STANDINGS", "scope": "RYDER_MATCH", "target_id": partido, "theme": "light"},
    )
    assert respuesta.status_code == 201, respuesta.text
    referencia = respuesta.json()["url"].rsplit("/c/", 1)[1]

    await sql_en_la_bd_de_test("DELETE FROM matches WHERE id = :id", id=partido)
    client.cookies.clear()
    ficha = await client.get(f"{SHARES}/{referencia}")

    assert ficha.json()["state"] == "GONE"


async def test_a14_finished_ryder_match_without_result_is_409(client: AsyncClient):
    """
    Given: un partido terminado sin resultado guardado
    When: lo comparte su organizador
    Then: 409 NO_RESULT, nunca un «AS» inventado
    """
    montaje, partido = await _partido_privado_terminado(client)
    await sql_en_la_bd_de_test("UPDATE matches SET result = NULL WHERE id = :id", id=partido)
    set_auth_cookies(client, montaje["creador"]["cookies"])

    respuesta = await client.post(
        SHARES,
        json={"kind": "STANDINGS", "scope": "RYDER_MATCH", "target_id": partido, "theme": "light"},
    )

    assert respuesta.status_code == 409, respuesta.text
    assert respuesta.json()["reason"] == "NO_RESULT"


async def test_g1_sharer_deletes_account_and_the_link_goes_generic(client: AsyncClient):
    """
    Given: una organizadora que compartió su Ryder, ya terminada
    When: borra su cuenta
    Then: su compartido ya no existe (404) y la tarjeta es la genérica
    """
    ana, torneo, referencia = await _compartido(client)
    await sql_en_la_bd_de_test(
        "UPDATE competitions SET status = 'COMPLETED' WHERE id = :id", id=torneo["id"]
    )
    set_auth_cookies(client, ana["cookies"])

    borrado = await client.post("/api/v1/users/me/delete", json={"password": CLAVE})
    assert borrado.status_code == 200, borrado.text
    client.cookies.clear()

    assert (await client.get(f"{SHARES}/{referencia}")).status_code == 404
    assert "<title>Comeback Golf</title>" in (await client.get(f"{SHARES}/{referencia}/card")).text
