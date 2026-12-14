"""
Las rutas de los sobres, montadas de verdad (FE #655).

Lo que un test unitario no ve: que las tres rutas existen, que la inyección de
dependencias monta el Unit of Work **con su repositorio de sobres** —en la sala
de draft eso faltaba y solo lo vio la integración— y que la sesión y el CSRF
dejan pasar.
"""

from uuid import uuid4

import pytest
from httpx import AsyncClient

from tests.conftest import create_admin_user, create_authenticated_user, set_auth_cookies

pytestmark = [pytest.mark.asyncio]


class TestLasRutasDeLosSobres:
    async def test_una_sesion_que_no_existe_responde_404_y_no_revienta(self, client: AsyncClient):
        """Con la UoW mal montada esto sería un 500, no un 404."""
        usuario = await create_authenticated_user(
            client, "sobres-1@test.com", "P@ssw0rd123!", "Sobres", "Uno"
        )
        set_auth_cookies(client, usuario["cookies"])

        respuesta = await client.get(f"/api/v1/competitions/rounds/{uuid4()}/envelopes")

        assert respuesta.status_code == 404, respuesta.text

    async def test_entregar_en_una_sesion_que_no_existe_tambien(self, client: AsyncClient):
        usuario = await create_authenticated_user(
            client, "sobres-2@test.com", "P@ssw0rd123!", "Sobres", "Dos"
        )
        set_auth_cookies(client, usuario["cookies"])

        respuesta = await client.put(
            f"/api/v1/competitions/rounds/{uuid4()}/envelope",
            json={"entries": [[str(uuid4())]]},
        )

        assert respuesta.status_code == 404, respuesta.text

    async def test_abrirlos_en_una_sesion_que_no_existe_tambien(self, client: AsyncClient):
        usuario = await create_authenticated_user(
            client, "sobres-3@test.com", "P@ssw0rd123!", "Sobres", "Tres"
        )
        set_auth_cookies(client, usuario["cookies"])

        respuesta = await client.post(f"/api/v1/competitions/rounds/{uuid4()}/envelopes/reveal")

        assert respuesta.status_code == 404, respuesta.text

    async def test_sin_sesion_no_se_entrega_nada(self, client: AsyncClient):
        client.cookies.clear()

        respuesta = await client.put(
            f"/api/v1/competitions/rounds/{uuid4()}/envelope",
            json={"entries": [[str(uuid4())]]},
        )

        assert respuesta.status_code in (401, 403), respuesta.text

    async def test_abrir_sin_el_permiso_de_los_dos_es_un_409_con_el_motivo(
        self, client: AsyncClient
    ):
        """BE #374: el rechazo llega como 409 con su motivo, no como un 500.

        El caso de uso se sustituye por uno que rechaza: montar por la API un
        torneo con capitanes, equipos y dos sobres entregados es otra prueba, y
        la regla ya la cubren los tests del caso de uso.
        """
        from main import app
        from src.config.dependencies import get_reveal_envelopes_use_case
        from src.modules.competition.application.use_cases.reveal_envelopes_use_case import (
            EarlyRevealNeedsBothCaptainsError,
        )

        class _Rechaza:
            async def execute(self, *args, **kwargs):
                raise EarlyRevealNeedsBothCaptainsError("Hacen falta los dos capitanes")

        usuario = await create_authenticated_user(
            client, "sobres-4@test.com", "P@ssw0rd123!", "Sobres", "Cuatro"
        )
        set_auth_cookies(client, usuario["cookies"])
        app.dependency_overrides[get_reveal_envelopes_use_case] = _Rechaza
        try:
            respuesta = await client.post(f"/api/v1/competitions/rounds/{uuid4()}/envelopes/reveal")
        finally:
            app.dependency_overrides.pop(get_reveal_envelopes_use_case, None)

        assert respuesta.status_code == 409, respuesta.text
        assert "los dos capitanes" in respuesta.json()["detail"]

    async def test_a1_la_ruta_le_dice_al_caso_de_uso_que_mira_un_admin(self, client: AsyncClient):
        """
        Given: un admin
        When: mira los sobres de una sesión
        Then: la ruta le dice al caso de uso que es admin, que los ve (27 oct 2026)
        """
        from main import app
        from src.config.dependencies import (
            get_envelopes_use_case,
            get_ve_la_ronda_use_case,
        )
        from src.modules.competition.application.dto.puerta_de_la_privada_dto import (
            LaVeResponseDTO,
        )
        from src.modules.competition.application.exceptions import RoundNotFoundError

        class _PuertaAbierta:
            async def execute(self, _request):
                return LaVeResponseDTO(la_ve=True)

        llamadas = []

        class _Apunta:
            async def execute(self, *args, **kwargs):
                llamadas.append(kwargs)
                raise RoundNotFoundError("no existe")

        admin = await create_admin_user(
            client, f"sobres_admin_{uuid4().hex[:6]}@test.com", "P@ssw0rd123!", "Ad", "Min"
        )
        set_auth_cookies(client, admin["cookies"])
        app.dependency_overrides[get_envelopes_use_case] = _Apunta
        # La puerta de la privada (11 dic 2026), abierta: aquí solo importa la llamada
        app.dependency_overrides[get_ve_la_ronda_use_case] = _PuertaAbierta
        try:
            r = await client.get(f"/api/v1/competitions/rounds/{uuid4()}/envelopes")
        finally:
            app.dependency_overrides.pop(get_envelopes_use_case, None)
            app.dependency_overrides.pop(get_ve_la_ronda_use_case, None)

        assert r.status_code == 404
        assert llamadas == [{"is_admin": True}]
