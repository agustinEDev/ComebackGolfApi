"""
Invitar por WhatsApp desde el asistente de la partida rápida, de punta a punta sobre
PostgreSQL (ADR-067, 15 dic 2026).

| Caso | Situación                                              | Resultado                              |
|------|--------------------------------------------------------|----------------------------------------|
| X1   | Ana guarda la partida sin empezar, prepara un sitio    | 201 `prepared` (el reintento, 200); el |
|      | (y lo reintenta) y                                     | enlace sale; vista                     |
|      | pide su enlace; Juan lo abre y entra antes de          | previa CLOSED y entrar 409 CLOSED;     |
|      | confirmarlo; Ana lo confirma; Juan entra               | confirmado, OPEN con la blanca y entra |
| X2   | Ana cierra el formulario: quita el sitio               | Su enlace, REVOKED                     |
| X3   | Ana cancela el asistente (DELETE de la partida)        | 204; la partida, 404; su enlace,       |
|      |                                                        | REVOKED; empezada, 409                 |
| X4   | «Confirmar e iniciar» con el id de la guardada         | 201 en juego, con el sitio; con uno sin|
|      |                                                        | confirmar, 409 SLOT_NOT_CONFIRMED      |
| X5   | Confirmar con una barra que el campo no tiene / sin    | 422 / 422 / 409 SLOT_NOT_AVAILABLE     |
|      | barra / algo que no es un sitio                        |                                        |
| X6   | DELETE de la partida por otro / de una que no existe   | 403 / 404                              |
| X7   | Preparar con el id de alguien que ya está / en parejas | 409 / 422                              |
|      | sin equipo                                             |                                        |
| X8   | Crear la del asistente con el id de la web, y          | 201 y luego 200 la misma; no sale en   |
|      | reintentarlo                                           | «Mis partidas» hasta empezar           |
| X9   | «Confirmar e iniciar» con otros ajustes                | 409 PENDING_SETTINGS_CHANGED           |
| X10  | Una pendiente de antes (no del asistente): preparar un | 409 QUICK_MATCH_NOT_FROM_WIZARD los dos|
|      | sitio / borrarla                                       |                                        |
| X11  | Dos crean a la vez con el mismo id de la web           | Una partida: 201 y 200 con el mismo id |
| X12  | Cancelar el asistente cuando Juan ya ocupó su sitio (y | El aviso a Ana de que entró, borrado   |
|      | se fue)                                                | aunque ya no esté                      |
| X13  | El reintento no ve la que ya hay y choca al guardarla  | 200 con la misma (el choque de la      |
|      | (la clave primaria)                                    | clave se traduce), no un 500           |
| X14  | Juan entra por su enlace ANTES de «Confirmar e        | Tras empezar, Juan anota su hoyo (200):|
|      | iniciar», que no le cuenta entre los anotadores        | queda de anotador de sí mismo          |
| X15  | Juan entró en el sitio; Ana le libera y pide otro      | Ana ve el `slot_id` de la fila de Juan |
|      | enlace con ese id                                      | (Juan no); con él, el enlace del sitio |
|      |                                                        | (gastado) y sacar otro: OPEN y entra   |
|      |                                                        | Bea. Con ese id, Bea u otra partida de |
|      |                                                        | Ana: 404 (Bea con el sitio, también W2)|
| X16  | En juego, Ana libera a Juan y vuelve a leer la partida | El sitio libre, `released` solo para   |
|      | (recarga); pide su enlace con el id del sitio, lo saca | Ana (Luis, false); enlace gastado,     |
|      | de nuevo y Bea entra                                   | rotate 200, Bea entra; la marca se va  |
| X17  | Sin empezar, Ana libera a Juan; la empieza y mira «mis | `released` en la respuesta de liberar, |
|      | partidas» (la del asistente sin empezar no sale)       | en la de empezar y en /me              |
| X18  | Terminada, con el sitio liberado: Ana la ve en el      | `released` en el detalle; en la        |
|      | detalle y en /shared; Bea, amiga de Luis, en /shared   | compartida, false para las dos         |
| X19  | Sitio liberado y la partida cancelada, o terminada     | `released` false para Ana: ya no se    |
|      | hace más de 48 h                                       | puede ocupar                           |
| X20  | Sin empezar, Ana quita a Juan del sitio, o Juan se va  | `released` true para Ana; con el id del|
|      | solo; Ana relee, pide el enlace y saca otro; Bea entra | sitio, el enlace (gastado), rotate y   |
|      |                                                        | Bea entra; la marca se va              |
| X21  | En juego, Ana quita a Juan, o Juan se va solo          | 409: en juego solo se libera («Liberar»|
|      |                                                        | , X16); la partida sigue igual         |
"""

import uuid

import pytest
from httpx import AsyncClient

from tests.conftest import set_auth_cookies, sql_en_la_bd_de_test
from tests.integration.api.v1.test_enlaces_personales_endpoints import (
    ENLACES,
    PARTIDAS,
    _detalle,
    _enlace,
    _enlaces_de,
    _entra,
    _partida as _partida_de_antes,
    _persona,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def _partida(client, ana, **mas) -> str:
    """Una partida del asistente sin empezar (Stableford), en un campo nuevo."""
    de_antes = await _partida_de_antes(client, ana)
    campo = (await _detalle(client, ana, de_antes))["golf_course_id"]
    set_auth_cookies(client, ana["cookies"])
    r = await client.post(
        PARTIDAS,
        json={"golf_course_id": campo, "scoring_format": "STABLEFORD", "from_wizard": True, **mas},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _prepara(client, ana, partida, sitio=None):
    set_auth_cookies(client, ana["cookies"])
    sitio = sitio or str(uuid.uuid4())
    r = await client.post(f"{PARTIDAS}/{partida}/participants/slot", json={"participant_id": sitio})
    return sitio, r


async def _confirma(client, ana, partida, sitio, **mas):
    set_auth_cookies(client, ana["cookies"])
    datos = {"first_name": "Juan", "last_name": "Pérez", "tee_color": "WHITE"}
    datos["tee_gender"] = "MALE"
    datos.update(mas)
    datos = {k: v for k, v in datos.items() if v is not None}
    return await client.patch(f"{PARTIDAS}/{partida}/participants/{sitio}/slot", json=datos)


async def _vista(client, token):
    client.cookies.clear()
    return (await client.get(f"{ENLACES}/{token}")).json()


class TestElSitioDeWhatsApp:
    async def test_prepare_link_then_confirm_join_opens(self, client: AsyncClient):
        """
        X1. Given la partida sin empezar de Ana
        When: prepara un sitio, pide su enlace; Juan lo abre y entra; Ana lo confirma; Juan
              entra
        Then: 201 `prepared`; el enlace sale antes de confirmar; CLOSED y 409 CLOSED sin
              confirmar; confirmado, OPEN con la blanca, y Juan entra en su sitio
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        # El sitio no lleva hándicap: en un Stableford, el de su perfil (si no, 400)
        await sql_en_la_bd_de_test(
            "update users set handicap = 18.0 where id = :u", u=juan["user"]["id"]
        )
        partida = await _partida(client, ana)

        sitio, preparado = await _prepara(client, ana, partida)
        _, otra_vez = await _prepara(client, ana, partida, sitio)
        enlace = await _enlace(client, ana, partida, sitio)
        token = enlace.json()["token"]
        antes = await _vista(client, token)
        temprano = await _entra(client, juan, token)
        confirmado = await _confirma(client, ana, partida, sitio)
        despues = await _vista(client, token)
        entra = await _entra(client, juan, token)

        assert preparado.status_code == 201, preparado.text
        # El reintento: la misma partida, sin preparar otro
        assert otra_vez.status_code == 200, otra_vez.text
        suyo = next(p for p in preparado.json()["participants"] if p["participant_id"] == sitio)
        assert (suyo["prepared"], suyo["first_name"], suyo["tee_color"]) == (True, None, None)
        assert enlace.status_code == 200, enlace.text
        assert antes["state"] == "CLOSED"
        assert (temprano.status_code, temprano.json()["reason"]) == (409, "CLOSED")
        assert confirmado.status_code == 200, confirmado.text
        assert (despues["state"], despues["tee_color"]) == ("OPEN", "WHITE")
        assert entra.status_code == 200, entra.text
        jugador = next(
            p
            for p in (await _detalle(client, ana, partida))["participants"]
            if p["user_id"] == juan["user"]["id"]
        )
        assert (jugador["tee_color"], jugador["slot_name"]) == ("WHITE", "Juan Pérez")

    async def test_remove_prepared_slot_revokes_link(self, client: AsyncClient):
        """
        X2. Given un sitio preparado con su enlace
        When: Ana cierra el formulario sin enviar (quita el sitio)
        Then: su enlace queda anulado
        """
        ana = await _persona(client, "Ana")
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        token = (await _enlace(client, ana, partida, sitio)).json()["token"]

        set_auth_cookies(client, ana["cookies"])
        quitado = await client.delete(f"{PARTIDAS}/{partida}/participants/{sitio}")

        assert quitado.status_code == 200, quitado.text
        assert (await _vista(client, token))["state"] == "REVOKED"

    async def test_delete_pending_match_revokes_its_links(self, client: AsyncClient):
        """
        X3. Given la partida sin empezar de Ana con un sitio confirmado y su enlace enviado
        When: Ana cancela el asistente (DELETE de la partida), y lo intenta con una empezada
        Then: 204; la partida ya no existe; el enlace, REVOKED; la empezada, 409
        """
        ana = await _persona(client, "Ana")
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        await _confirma(client, ana, partida, sitio)
        token = (await _enlace(client, ana, partida, sitio)).json()["token"]
        empezada = await _partida(client, ana)
        set_auth_cookies(client, ana["cookies"])
        await client.post(f"{PARTIDAS}/{empezada}/start", json={"scorer_ids": [ana["user"]["id"]]})

        set_auth_cookies(client, ana["cookies"])
        borrada = await client.delete(f"{PARTIDAS}/{partida}")
        leida = await client.get(f"{PARTIDAS}/{partida}")
        no_se_borra = await client.delete(f"{PARTIDAS}/{empezada}")

        assert borrada.status_code == 204, borrada.text
        assert leida.status_code == 404
        assert (await _vista(client, token))["state"] == "REVOKED"
        assert no_se_borra.status_code == 409, no_se_borra.text

    async def test_start_saved_pending_with_its_slot(self, client: AsyncClient):
        """
        X4. Given la partida sin empezar del asistente, con un sitio (y otra con uno sin
            confirmar)
        When: «Confirmar e iniciar» con su id
        Then: 201 en juego con el sitio; la del sitio sin confirmar, 409 SLOT_NOT_CONFIRMED
        """
        ana = await _persona(client, "Ana")
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        await _confirma(client, ana, partida, sitio)
        otra = await _partida(client, ana)
        await _prepara(client, ana, otra)
        campos = {p: (await _detalle(client, ana, p))["golf_course_id"] for p in (partida, otra)}

        def _inicio(quick_match_id):
            return {
                "quick_match_id": quick_match_id,
                "golf_course_id": campos[quick_match_id],
                "scoring_format": "STABLEFORD",
                "participants": [],
                "scorer_user_ids": [ana["user"]["id"]],
            }

        set_auth_cookies(client, ana["cookies"])
        iniciada = await client.post(f"{PARTIDAS}/start", json=_inicio(partida))
        sin_confirmar = await client.post(f"{PARTIDAS}/start", json=_inicio(otra))

        assert iniciada.status_code == 201, iniciada.text
        assert iniciada.json()["status"] == "IN_PROGRESS"
        assert sitio in {p["participant_id"] for p in iniciada.json()["participants"]}
        assert (sin_confirmar.status_code, sin_confirmar.json()["error_code"]) == (
            409,
            "SLOT_NOT_CONFIRMED",
        )

    @pytest.mark.parametrize("caso", ["barra_ajena", "sin_barra", "no_es_sitio"])
    async def test_confirm_invalid_slot_refused(self, client: AsyncClient, caso):
        """
        X5. Given un sitio preparado
        When: se confirma con una barra que el campo no tiene, sin barra, o algo que no es un
              sitio (el propio creador)
        Then: 422 / 422 / 409 SLOT_NOT_AVAILABLE
        """
        ana = await _persona(client, "Ana")
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        objetivo, mas, esperado = {
            "barra_ajena": (sitio, {"tee_color": "RED", "tee_gender": "FEMALE"}, 422),
            "sin_barra": (sitio, {"tee_color": None, "tee_gender": None}, 422),
            "no_es_sitio": (ana["user"]["id"], {}, 409),
        }[caso]

        r = await _confirma(client, ana, partida, objetivo, **mas)

        assert r.status_code == esperado, r.text
        if caso == "no_es_sitio":
            assert r.json()["error_code"] == "SLOT_NOT_AVAILABLE"

    @pytest.mark.parametrize("caso", ["otro", "no_existe"])
    async def test_delete_pending_not_allowed_403_404(self, client: AsyncClient, caso):
        """
        X6. Given la partida sin empezar de Ana
        When: la borra Bea, o Ana borra una que no existe
        Then: 403 / 404, y la de Ana sigue
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        partida = await _partida(client, ana)
        quien, objetivo, esperado = {
            "otro": (bea, partida, 403),
            "no_existe": (ana, str(uuid.uuid4()), 404),
        }[caso]

        set_auth_cookies(client, quien["cookies"])
        r = await client.delete(f"{PARTIDAS}/{objetivo}")

        assert r.status_code == esperado, r.text
        set_auth_cookies(client, ana["cookies"])
        assert (await client.get(f"{PARTIDAS}/{partida}")).status_code == 200

    async def test_prepare_slot_taken_id_or_pairs_without_team_refused(self, client: AsyncClient):
        """
        X7. Given la partida de Ana, y otra por parejas
        When: prepara un sitio con el id de alguien que ya está (ella misma), y otro en la de
              parejas sin equipo
        Then: 409 / 422
        """
        ana = await _persona(client, "Ana")
        partida = await _partida(client, ana)
        detalle = await _detalle(client, ana, partida)
        set_auth_cookies(client, ana["cookies"])
        parejas = await client.post(
            PARTIDAS,
            json={
                "golf_course_id": detalle["golf_course_id"],
                "match_format": "FOURBALL",
                "from_wizard": True,
            },
        )

        _, ya_esta = await _prepara(client, ana, partida, ana["user"]["id"])
        _, sin_equipo = await _prepara(client, ana, parejas.json()["id"])

        assert ya_esta.status_code == 409, ya_esta.text
        assert sin_equipo.status_code == 422, sin_equipo.text

    async def test_create_wizard_match_web_id_idempotent_and_hidden(self, client: AsyncClient):
        """
        X8. Given el id que genera la web
        When: Ana crea la partida del asistente con él, lo reintenta, mira «Mis partidas» y la
              empieza
        Then: 201 y luego 200 con la misma; no sale en «Mis partidas» hasta empezar
        """
        ana = await _persona(client, "Ana")
        otra = await _partida_de_antes(client, ana)
        campo = (await _detalle(client, ana, otra))["golf_course_id"]
        web = str(uuid.uuid4())
        cuerpo = {
            "quick_match_id": web,
            "golf_course_id": campo,
            "scoring_format": "STABLEFORD",
            "from_wizard": True,
        }

        set_auth_cookies(client, ana["cookies"])
        primera = await client.post(PARTIDAS, json=cuerpo)
        otra_vez = await client.post(PARTIDAS, json=cuerpo)
        antes = (await client.get(f"{PARTIDAS}/me")).json()
        sitio, _ = await _prepara(client, ana, web)
        await _confirma(client, ana, web, sitio)
        set_auth_cookies(client, ana["cookies"])
        await client.post(f"{PARTIDAS}/{web}/start", json={"scorer_ids": [ana["user"]["id"]]})
        despues = (await client.get(f"{PARTIDAS}/me")).json()

        assert (primera.status_code, primera.json()["id"]) == (201, web)
        assert (otra_vez.status_code, otra_vez.json()["id"]) == (200, web)
        assert web not in {q["id"] for q in antes["quick_matches"]}
        assert otra in {q["id"] for q in antes["quick_matches"]}
        assert web in {q["id"] for q in despues["quick_matches"]}

    async def test_start_saved_pending_other_settings_409(self, client: AsyncClient):
        """
        X9. Given la partida del asistente (Stableford) con un sitio confirmado
        When: «Confirmar e iniciar» la trae como Medal
        Then: 409 PENDING_SETTINGS_CHANGED
        """
        ana = await _persona(client, "Ana")
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        await _confirma(client, ana, partida, sitio)
        campo = (await _detalle(client, ana, partida))["golf_course_id"]

        set_auth_cookies(client, ana["cookies"])
        r = await client.post(
            f"{PARTIDAS}/start",
            json={
                "quick_match_id": partida,
                "golf_course_id": campo,
                "scoring_format": "MEDAL",
                "participants": [],
                "scorer_user_ids": [ana["user"]["id"]],
            },
        )

        assert (r.status_code, r.json()["error_code"]) == (409, "PENDING_SETTINGS_CHANGED")

    async def test_old_pending_prepare_or_delete_409(self, client: AsyncClient):
        """
        X10. Given una partida sin empezar de antes (no del asistente)
        When: Ana prepara un sitio en ella, y la intenta borrar
        Then: 409 QUICK_MATCH_NOT_FROM_WIZARD las dos veces; sigue ahí (se cancela con /cancel)
        """
        ana = await _persona(client, "Ana")
        vieja = await _partida_de_antes(client, ana)

        _, preparar = await _prepara(client, ana, vieja)
        set_auth_cookies(client, ana["cookies"])
        borrar = await client.delete(f"{PARTIDAS}/{vieja}")

        for r in (preparar, borrar):
            assert (r.status_code, r.json()["error_code"]) == (409, "QUICK_MATCH_NOT_FROM_WIZARD")
        assert (await client.get(f"{PARTIDAS}/{vieja}")).status_code == 200

    async def test_create_same_web_id_at_once_one_match(self, client: AsyncClient):
        """
        X11. Given el id que genera la web
        When: dos peticiones de Ana la crean a la vez con él
        Then: una sola partida: una 201 y otra 200, las dos con ese id
        """
        import asyncio

        from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import _propio

        ana = await _persona(client, "Ana")
        otra = await _partida_de_antes(client, ana)
        campo = (await _detalle(client, ana, otra))["golf_course_id"]
        web = str(uuid.uuid4())
        cuerpo = {
            "quick_match_id": web,
            "golf_course_id": campo,
            "scoring_format": "STABLEFORD",
            "from_wizard": True,
        }

        una, dos = await asyncio.gather(
            _propio(ana, "POST", PARTIDAS, json=cuerpo), _propio(ana, "POST", PARTIDAS, json=cuerpo)
        )

        assert sorted([una.status_code, dos.status_code]) == [200, 201], (una.text, dos.text)
        assert una.json()["id"] == dos.json()["id"] == web

    @pytest.mark.parametrize("se_fue", [False, True])
    async def test_delete_after_slot_claimed_forgets_creator_notice(
        self, client: AsyncClient, se_fue
    ):
        """
        X12. Given la partida del asistente con un sitio que Juan ya ocupó (Ana tiene su aviso),
             y Juan sigue o ya se fue
        When: Ana cancela el asistente
        Then: el aviso «Juan ha aceptado tu invitación» de esa partida ya no está
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        await sql_en_la_bd_de_test(
            "update users set handicap = 18.0 where id = :u", u=juan["user"]["id"]
        )
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        await _confirma(client, ana, partida, sitio)
        token = (await _enlace(client, ana, partida, sitio)).json()["token"]
        assert (await _entra(client, juan, token)).status_code == 200

        async def _avisos():
            fila = await sql_en_la_bd_de_test(
                "select count(*) from activity_events where user_id = :u "
                "and type = 'INVITE_LINK_SLOT_CLAIMED' and payload->>'quick_match_id' = :m",
                u=ana["user"]["id"],
                m=partida,
            )
            return fila.scalar()

        antes = await _avisos()
        if se_fue:
            set_auth_cookies(client, juan["cookies"])
            r = await client.delete(f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}")
            assert r.status_code == 200, r.text
        set_auth_cookies(client, ana["cookies"])
        borrada = await client.delete(f"{PARTIDAS}/{partida}")

        assert antes == 1
        assert borrada.status_code == 204, borrada.text
        assert await _avisos() == 0

    async def test_create_retry_collides_on_save_same_match(self, client: AsyncClient, monkeypatch):
        """
        X13. Given la partida del asistente ya creada con el id de la web
        When: un reintento con ese id no la ve al mirar (se cruzaron) y choca al guardarla
        Then: 200 con la misma: el choque de la clave primaria se traduce, no es un 500
        """
        from src.modules.quick_match.application.use_cases import (
            create_quick_match_use_case as caso,
        )

        ana = await _persona(client, "Ana")
        otra = await _partida_de_antes(client, ana)
        campo = (await _detalle(client, ana, otra))["golf_course_id"]
        web = str(uuid.uuid4())
        cuerpo = {
            "quick_match_id": web,
            "golf_course_id": campo,
            "scoring_format": "STABLEFORD",
            "from_wizard": True,
        }
        set_auth_cookies(client, ana["cookies"])
        assert (await client.post(PARTIDAS, json=cuerpo)).status_code == 201
        original = caso.la_que_ya_hay
        vistas: list = []

        async def no_la_ve_la_primera_vez(uow, quick_match_id, creator_id):
            vistas.append(1)
            if len(vistas) == 1:
                return None
            return await original(uow, quick_match_id, creator_id)

        monkeypatch.setattr(caso, "la_que_ya_hay", no_la_ve_la_primera_vez)

        set_auth_cookies(client, ana["cookies"])
        otra_vez = await client.post(PARTIDAS, json=cuerpo)

        assert (otra_vez.status_code, otra_vez.json()["id"]) == (200, web)
        assert len(vistas) == 2

    async def test_score_own_hole_after_joining_before_start_returns_200(self, client: AsyncClient):
        """
        X14. Given la partida del asistente con un sitio confirmado
        When: Juan entra con su enlace antes de «Confirmar e iniciar», que se envía solo con
              Ana de anotadora, y después Juan anota su hoyo 1
        Then: 200: Juan queda de anotador de sí mismo, como si hubiera entrado en juego
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        await sql_en_la_bd_de_test(
            "update users set handicap = 18.0 where id = :u", u=juan["user"]["id"]
        )
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        await _confirma(client, ana, partida, sitio)
        token = (await _enlace(client, ana, partida, sitio)).json()["token"]
        assert (await _entra(client, juan, token)).status_code == 200
        campo = (await _detalle(client, ana, partida))["golf_course_id"]

        set_auth_cookies(client, ana["cookies"])
        iniciada = await client.post(
            f"{PARTIDAS}/start",
            json={
                "quick_match_id": partida,
                "golf_course_id": campo,
                "scoring_format": "STABLEFORD",
                "participants": [],
                "scorer_user_ids": [ana["user"]["id"]],
            },
        )
        set_auth_cookies(client, juan["cookies"])
        anota = await client.post(f"{PARTIDAS}/{partida}/holes/1/score", json={"score": 5})

        assert iniciada.status_code == 201, iniciada.text
        assert anota.status_code == 200, anota.text

    async def test_rotate_link_after_release_with_slot_id_lets_another_in(
        self, client: AsyncClient
    ):
        """
        X15. Given la partida del asistente en juego, con el sitio que ocupó Juan
        When: Ana mira la partida (y Juan), libera a Juan y pide el enlace del sitio con el
              `slot_id` de su fila; lo saca de nuevo y Bea entra con el nuevo
        Then: solo Ana ve el `slot_id`; con él sale el enlace del sitio (el gastado), y el
              nuevo deja entrar: OPEN, y Bea entra. Con ese id, Bea, o Ana desde otra partida
              suya: 404
        """
        ana, juan, bea = [await _persona(client, n) for n in ("Ana", "Juan", "Bea")]
        for persona in (juan, bea):
            await sql_en_la_bd_de_test(
                "update users set handicap = 18.0 where id = :u", u=persona["user"]["id"]
            )
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        await _confirma(client, ana, partida, sitio)
        token = (await _enlace(client, ana, partida, sitio)).json()["token"]
        assert (await _entra(client, juan, token)).status_code == 200
        set_auth_cookies(client, ana["cookies"])
        empieza = await client.post(
            f"{PARTIDAS}/{partida}/start", json={"scorer_ids": [ana["user"]["id"]]}
        )
        otra_partida = await _partida(client, ana)
        antes = await _enlaces_de(partida)

        fila_de_ana = next(
            p
            for p in (await _detalle(client, ana, partida))["participants"]
            if p["user_id"] == juan["user"]["id"]
        )
        set_auth_cookies(client, juan["cookies"])
        de_juan = (await client.get(f"{PARTIDAS}/{partida}")).json()["participants"]
        set_auth_cookies(client, ana["cookies"])
        liberado = await client.post(
            f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release"
        )
        enlace = await _enlace(client, ana, partida, fila_de_ana["slot_id"])
        ajenos = [
            await _enlace(client, bea, partida, fila_de_ana["slot_id"]),
            await _enlace(client, ana, otra_partida, fila_de_ana["slot_id"]),
        ]
        set_auth_cookies(client, ana["cookies"])
        otro = await client.post(f"{ENLACES}/{enlace.json()['id']}/rotate")
        vista = await _vista(client, otro.json()["token"])
        entra = await _entra(client, bea, otro.json()["token"])

        assert empieza.status_code == 200, empieza.text
        assert empieza.json()["status"] == "IN_PROGRESS"
        assert [(gastado, anulado) for _, anulado, gastado in antes] == [(True, False)]
        assert fila_de_ana["slot_id"] == sitio
        assert all(p["slot_id"] is None for p in de_juan)
        assert liberado.status_code == 200, liberado.text
        assert enlace.status_code == 200, enlace.text
        assert enlace.json()["personal_for"] == sitio
        assert enlace.json()["used_at"] is not None
        assert [a.status_code for a in ajenos] == [404, 404]
        assert otro.status_code == 200, otro.text
        assert vista["state"] == "OPEN"
        assert entra.status_code == 200, entra.text

    async def test_reload_after_release_with_released_flag_lets_another_in(
        self, client: AsyncClient
    ):
        """
        X16. Given la partida del asistente en juego con dos sitios: Juan en uno, Luis en el
              otro
        When: Ana libera a Juan y vuelve a leer la partida (recarga, nada en memoria); pide
              el enlace con el `participant_id` del sitio marcado, lo saca de nuevo y Bea
              entra con el nuevo
        Then: el sitio libre lleva `released` true solo para Ana (Luis lo ve false); su
              enlace es el gastado, el nuevo deja entrar a Bea, y al ocuparlo la marca se va
        """
        ana, juan, luis, bea = [await _persona(client, n) for n in ("Ana", "Juan", "Luis", "Bea")]
        for persona in (juan, luis, bea):
            await sql_en_la_bd_de_test(
                "update users set handicap = 18.0 where id = :u", u=persona["user"]["id"]
            )
        partida = await _partida(client, ana)
        sitios = []
        for persona in (juan, luis):
            sitio, _ = await _prepara(client, ana, partida)
            await _confirma(client, ana, partida, sitio)
            token = (await _enlace(client, ana, partida, sitio)).json()["token"]
            assert (await _entra(client, persona, token)).status_code == 200
            sitios.append(sitio)
        set_auth_cookies(client, ana["cookies"])
        empieza = await client.post(
            f"{PARTIDAS}/{partida}/start", json={"scorer_ids": [ana["user"]["id"]]}
        )
        set_auth_cookies(client, ana["cookies"])
        liberado = await client.post(
            f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release"
        )

        recargada = await _detalle(client, ana, partida)
        de_luis = await _detalle(client, luis, partida)
        marcados = [p["participant_id"] for p in recargada["participants"] if p["released"]]
        assert marcados == [sitios[0]]
        enlace = await _enlace(client, ana, partida, marcados[0])
        set_auth_cookies(client, ana["cookies"])
        otro = await client.post(f"{ENLACES}/{enlace.json()['id']}/rotate")
        entra = await _entra(client, bea, otro.json()["token"])
        despues = await _detalle(client, ana, partida)

        assert empieza.status_code == 200, empieza.text
        assert liberado.status_code == 200, liberado.text
        assert not any(p["released"] for p in de_luis["participants"])
        assert enlace.status_code == 200, enlace.text
        assert enlace.json()["used_at"] is not None
        assert otro.status_code == 200, otro.text
        assert entra.status_code == 200, entra.text
        assert not any(p["released"] for p in despues["participants"])

    async def test_release_before_start_shows_released_in_release_me_and_start(
        self, client: AsyncClient
    ):
        """
        X17. Given la partida del asistente sin empezar, con el sitio que ocupó Juan
        When: Ana le libera, la empieza con «Confirmar e iniciar» y mira «mis partidas»
        Then: el sitio libre lleva `released` true en la respuesta de liberar, en la de
              empezar y en /me (la marca se guarda: no depende de la pantalla)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        await sql_en_la_bd_de_test(
            "update users set handicap = 18.0 where id = :u", u=juan["user"]["id"]
        )
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        await _confirma(client, ana, partida, sitio)
        token = (await _enlace(client, ana, partida, sitio)).json()["token"]
        assert (await _entra(client, juan, token)).status_code == 200
        campo = (await _detalle(client, ana, partida))["golf_course_id"]

        set_auth_cookies(client, ana["cookies"])
        liberado = await client.post(
            f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release"
        )
        iniciada = await client.post(
            f"{PARTIDAS}/start",
            json={
                "quick_match_id": partida,
                "golf_course_id": campo,
                "scoring_format": "STABLEFORD",
                "participants": [],
                "scorer_user_ids": [ana["user"]["id"]],
            },
        )
        # «Mis partidas» no trae la del asistente sin empezar (X8): empezada, sí
        set_auth_cookies(client, ana["cookies"])
        mias = (await client.get(f"{PARTIDAS}/me")).json()["quick_matches"]
        en_me = next(m for m in mias if m["id"] == partida)

        def marcados(respuesta: dict) -> list:
            return [p["participant_id"] for p in respuesta["participants"] if p["released"]]

        assert liberado.status_code == 200, liberado.text
        assert iniciada.status_code == 201, iniciada.text
        assert marcados(liberado.json()) == [sitio]
        assert marcados(en_me) == [sitio]
        assert marcados(iniciada.json()) == [sitio]

    async def _liberado_en_juego(self, client: AsyncClient):
        """En juego, Juan en un sitio y Luis en otro; Ana libera a Juan. (ana, luis, partida, sitio)"""
        ana, juan, luis = [await _persona(client, n) for n in ("Ana", "Juan", "Luis")]
        for persona in (juan, luis):
            await sql_en_la_bd_de_test(
                "update users set handicap = 18.0 where id = :u", u=persona["user"]["id"]
            )
        partida = await _partida(client, ana)
        sitios = []
        for persona in (juan, luis):
            sitio, _ = await _prepara(client, ana, partida)
            await _confirma(client, ana, partida, sitio)
            token = (await _enlace(client, ana, partida, sitio)).json()["token"]
            assert (await _entra(client, persona, token)).status_code == 200
            sitios.append(sitio)
        set_auth_cookies(client, ana["cookies"])
        r = await client.post(
            f"{PARTIDAS}/{partida}/start", json={"scorer_ids": [ana["user"]["id"]]}
        )
        assert r.status_code == 200, r.text
        set_auth_cookies(client, ana["cookies"])
        r = await client.post(f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release")
        assert r.status_code == 200, r.text
        return ana, luis, partida, sitios[0]

    async def test_shared_view_with_released_slot_is_false_for_everyone(self, client: AsyncClient):
        """
        X18. Given la partida terminada con el sitio que Ana liberó de Juan; Bea, amiga de
              Luis, no juega
        When: Ana la ve en el detalle y en /shared, y Bea en /shared
        Then: `released` en el detalle de Ana; en la compartida, false para las dos
        """
        from tests.integration.api.v1.test_quick_match_shared_view_endpoint import (
            _make_friends,
        )

        ana, luis, partida, sitio = await self._liberado_en_juego(client)
        bea = await _persona(client, "Bea")
        await _make_friends(client, luis, bea)
        set_auth_cookies(client, ana["cookies"])
        assert (await client.post(f"{PARTIDAS}/{partida}/complete")).status_code == 200

        detalle = await _detalle(client, ana, partida)
        set_auth_cookies(client, ana["cookies"])
        de_ana = await client.get(f"{PARTIDAS}/{partida}/shared")
        set_auth_cookies(client, bea["cookies"])
        de_bea = await client.get(f"{PARTIDAS}/{partida}/shared")

        assert [p["participant_id"] for p in detalle["participants"] if p["released"]] == [sitio]
        assert de_ana.status_code == 200, de_ana.text
        assert de_bea.status_code == 200, de_bea.text
        assert not any(p["released"] for p in de_ana.json()["participants"])
        assert not any(p["released"] for p in de_bea.json()["participants"])

    @pytest.mark.parametrize("como", ["cancelada", "fuera_de_plazo"])
    async def test_closed_window_with_released_slot_is_false(self, client: AsyncClient, como):
        """
        X19. Given el sitio que Ana liberó de Juan en juego
        When: la partida se cancela, o termina y pasan más de 48 h
        Then: `released` false para Ana: el sitio ya no se puede ocupar
        """
        ana, _, partida, _ = await self._liberado_en_juego(client)
        set_auth_cookies(client, ana["cookies"])
        if como == "cancelada":
            r = await client.post(f"{PARTIDAS}/{partida}/cancel")
        else:
            r = await client.post(f"{PARTIDAS}/{partida}/complete")
            await sql_en_la_bd_de_test(
                "update quick_matches set finished_at = finished_at - interval '49 hours' "
                "where id = :m",
                m=partida,
            )
        detalle = await _detalle(client, ana, partida)

        assert r.status_code == 200, r.text
        assert not any(p["released"] for p in detalle["participants"])

    @pytest.mark.parametrize("quien_sale", ["ana_le_quita", "se_va_el"])
    async def test_remove_before_start_marks_slot_and_lets_another_in(
        self, client: AsyncClient, quien_sale
    ):
        """
        X20. Given la partida del asistente sin empezar, con el sitio que ocupó Juan
        When: Ana le quita, o se va él; Ana vuelve a leer la partida, pide el enlace con el
              id del sitio marcado, lo saca de nuevo y Bea entra
        Then: el sitio, `released` para Ana; su enlace es el gastado, el nuevo deja entrar a
              Bea y la marca se va (Agustín, 16 dic 2026)
        """
        ana, juan, bea = [await _persona(client, n) for n in ("Ana", "Juan", "Bea")]
        for persona in (juan, bea):
            await sql_en_la_bd_de_test(
                "update users set handicap = 18.0 where id = :u", u=persona["user"]["id"]
            )
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        await _confirma(client, ana, partida, sitio)
        token = (await _enlace(client, ana, partida, sitio)).json()["token"]
        assert (await _entra(client, juan, token)).status_code == 200

        set_auth_cookies(client, (ana if quien_sale == "ana_le_quita" else juan)["cookies"])
        sale = await client.delete(f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}")
        recargada = await _detalle(client, ana, partida)
        marcados = [p["participant_id"] for p in recargada["participants"] if p["released"]]
        assert sale.status_code == 200, sale.text
        assert marcados == [sitio]
        enlace = await _enlace(client, ana, partida, marcados[0])
        set_auth_cookies(client, ana["cookies"])
        otro = await client.post(f"{ENLACES}/{enlace.json()['id']}/rotate")
        entra = await _entra(client, bea, otro.json()["token"])
        despues = await _detalle(client, ana, partida)

        assert enlace.status_code == 200, enlace.text
        assert enlace.json()["used_at"] is not None
        assert otro.status_code == 200, otro.text
        assert entra.status_code == 200, entra.text
        assert not any(p["released"] for p in despues["participants"])

    @pytest.mark.parametrize("quien_sale", ["ana_le_quita", "se_va_el"])
    async def test_remove_in_play_is_rejected_and_nothing_marked(
        self, client: AsyncClient, quien_sale
    ):
        """
        X21. Given la partida del asistente en juego, con el sitio que ocupó Juan
        When: Ana le quita, o se va él
        Then: 409: en juego el hueco solo se libera («Liberar», X16); sin marca, Juan sigue
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        await sql_en_la_bd_de_test(
            "update users set handicap = 18.0 where id = :u", u=juan["user"]["id"]
        )
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        await _confirma(client, ana, partida, sitio)
        token = (await _enlace(client, ana, partida, sitio)).json()["token"]
        assert (await _entra(client, juan, token)).status_code == 200
        set_auth_cookies(client, ana["cookies"])
        r = await client.post(
            f"{PARTIDAS}/{partida}/start", json={"scorer_ids": [ana["user"]["id"]]}
        )
        assert r.status_code == 200, r.text

        set_auth_cookies(client, (ana if quien_sale == "ana_le_quita" else juan)["cookies"])
        sale = await client.delete(f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}")
        detalle = await _detalle(client, ana, partida)

        assert sale.status_code == 409, sale.text
        assert not any(p["released"] for p in detalle["participants"])
        assert juan["user"]["id"] in [p["user_id"] for p in detalle["participants"]]
