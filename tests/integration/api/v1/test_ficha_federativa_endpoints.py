"""
Las rutas de la ficha federativa del propio usuario (23 dic 2026):

    GET    /api/v1/handicaps/rfeg-candidates   las fichas de la RFEG que pueden ser la suya
    POST   /api/v1/handicaps/rfeg-record       confirmar una, por su licencia
    DELETE /api/v1/handicaps/rfeg-record       «No soy yo»

De punta a punta contra la base de datos: que la licencia se guarda en su columna,
que `GET /auth/current-user` la devuelve y que el refresco siguiente casa por ella.
"""

import uuid

import pytest
from httpx import AsyncClient

from main import app
from src.config.dependencies import get_handicap_service
from src.modules.user.domain.errors.handicap_errors import HandicapServiceUnavailableError
from src.modules.user.domain.value_objects.ficha_federativa import FichaFederativa
from tests.fakes.mock_handicap_service import MockHandicapService

LICENCIA = "GC01234567"
CANDIDATAS = "/api/v1/handicaps/rfeg-candidates"
FICHA = "/api/v1/handicaps/rfeg-record"
NO_FEDERADO = "/api/v1/handicaps/not-federated"
YO = "/api/v1/auth/current-user"
BADGE = "/api/v1/users/me/badge"


def _ficha(licencia: str = LICENCIA, nombre: str = "LUCAS MARIA PRADO TORRES CALVO", handicap=19.2):
    return FichaFederativa(
        licencia=licencia,
        nombre=nombre,
        club="CLUB DE GOLF DE PRUEBA",
        federacion="FEDERACIÓN GALLEGA DE GOLF",
        handicap=handicap,
    )


class _RfegCaida(MockHandicapService):
    async def buscar_candidatos(self, full_name):
        raise HandicapServiceUnavailableError("caída")

    async def buscar_por_licencia(self, licencia):
        raise HandicapServiceUnavailableError("caída")


def _la_rfeg_tiene(*fichas: FichaFederativa) -> None:
    servicio = MockHandicapService(default=None, fichas=list(fichas))
    app.dependency_overrides[get_handicap_service] = lambda: servicio


async def _entra(client: AsyncClient, pais: str | None = "ES") -> dict[str, str]:
    """Registra a «Lucas Prado-Torres Calvo» y devuelve la cabecera con su sesión."""
    correo = f"lucas-{uuid.uuid4().hex[:8]}@test.com"
    alta = {
        "email": correo,
        "password": "P@ssw0rd123!",
        "first_name": "Lucas",
        "last_name": "Prado-Torres Calvo",
        "accept_terms": True,
    }
    if pais:
        alta["country_code"] = pais
    registro = await client.post(
        "/api/v1/auth/register",
        json=alta,
        headers={"X-Test-Client-ID": f"register-{uuid.uuid4()}"},
    )
    assert registro.status_code == 201, registro.text
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": correo, "password": "P@ssw0rd123!"},
        headers={"X-Test-Client-ID": f"login-{uuid.uuid4()}"},
    )
    assert login.status_code == 200, login.text
    token = login.cookies["access_token"]
    client.cookies.clear()
    return {"Cookie": f"access_token={token}"}


@pytest.mark.integration
class TestFichaFederativaEndpoints:
    def setup_method(self):
        _la_rfeg_tiene(_ficha(), _ficha("CM00000009", "MARTA RUIZ SOTO", 2.0))

    def teardown_method(self):
        app.dependency_overrides.clear()

    @pytest.mark.parametrize(
        ("metodo", "ruta"),
        [("GET", CANDIDATAS), ("POST", FICHA), ("DELETE", FICHA), ("POST", NO_FEDERADO)],
    )
    async def test_sin_sesion_no_se_puede(self, client: AsyncClient, metodo, ruta):
        """Given nadie con sesión, When se llama a cualquiera de las tres, Then 401."""
        response = await client.request(metodo, ruta, json={"licence": LICENCIA})

        assert response.status_code == 401

    async def test_candidatas_solo_las_compatibles_con_su_nombre(self, client: AsyncClient):
        """Given una ficha con segundo nombre y otra ajena, When pide candidatas, Then solo la suya."""
        sesion = await _entra(client)

        response = await client.get(CANDIDATAS, headers=sesion)

        assert response.status_code == 200
        assert response.json() == {
            "candidates": [
                {
                    "licence": LICENCIA,
                    "full_name": "LUCAS MARIA PRADO TORRES CALVO",
                    "club": "CLUB DE GOLF DE PRUEBA",
                    "federation": "FEDERACIÓN GALLEGA DE GOLF",
                    "handicap": 19.2,
                }
            ]
        }

    async def test_candidatas_fuera_de_espana_vacia(self, client: AsyncClient):
        """Given una cuenta de otro país, When pide candidatas, Then lista vacía."""
        sesion = await _entra(client, pais="PT")

        response = await client.get(CANDIDATAS, headers=sesion)

        assert response.status_code == 200
        assert response.json() == {"candidates": []}

    async def test_candidatas_con_la_rfeg_caida_503_sin_detalles(self, client: AsyncClient):
        """Given la RFEG caída, When pide candidatas, Then 503 con el texto fijo."""
        sesion = await _entra(client)
        caida = _RfegCaida()
        app.dependency_overrides[get_handicap_service] = lambda: caida

        response = await client.get(CANDIDATAS, headers=sesion)

        assert response.status_code == 503
        assert response.json()["detail"] == "El servicio de hándicap no está disponible"

    async def test_confirmar_con_la_rfeg_caida_503_y_nada_guardado(self, client: AsyncClient):
        """Given la RFEG caída, When confirma una ficha, Then 503 y la cuenta sigue sin ficha."""
        sesion = await _entra(client)
        caida = _RfegCaida()
        app.dependency_overrides[get_handicap_service] = lambda: caida

        response = await client.post(FICHA, json={"licence": LICENCIA}, headers=sesion)

        assert response.status_code == 503
        yo = await client.get(YO, headers=sesion)
        assert yo.json()["rfeg_licence"] is None

    async def test_confirmar_guarda_la_licencia_y_el_handicap(self, client: AsyncClient):
        """Given su ficha entre las candidatas, When la confirma, Then quedan guardados y se ven al releer."""
        sesion = await _entra(client)

        response = await client.post(FICHA, json={"licence": LICENCIA}, headers=sesion)

        assert response.status_code == 200, response.text
        assert response.json()["rfeg_licence"] == LICENCIA
        assert response.json()["handicap"] == pytest.approx(19.2)
        yo = await client.get("/api/v1/auth/current-user", headers=sesion)
        assert yo.status_code == 200
        assert yo.json()["rfeg_licence"] == LICENCIA
        assert yo.json()["handicap"] == pytest.approx(19.2)

    async def test_tras_confirmar_el_boton_del_perfil_casa_por_licencia(self, client: AsyncClient):
        """Given la ficha confirmada, When la RFEG cambia su hándicap y pulsa actualizar, Then lo recibe."""
        sesion = await _entra(client)
        confirmada = await client.post(FICHA, json={"licence": LICENCIA}, headers=sesion)
        _la_rfeg_tiene(_ficha(handicap=17.8))

        response = await client.post(
            "/api/v1/handicaps/update", json={"user_id": confirmada.json()["id"]}, headers=sesion
        )

        assert response.status_code == 200, response.text
        assert response.json()["handicap"] == pytest.approx(17.8)

    async def test_confirmar_la_ficha_de_otro_400_y_no_guarda(self, client: AsyncClient):
        """Given la licencia de una ficha que no es compatible, When la confirma, Then 400 y sin ficha."""
        sesion = await _entra(client)

        response = await client.post(FICHA, json={"licence": "CM00000009"}, headers=sesion)

        assert response.status_code == 400
        yo = await client.get("/api/v1/auth/current-user", headers=sesion)
        assert yo.json()["rfeg_licence"] is None
        assert yo.json()["handicap"] is None

    @pytest.mark.parametrize("licencia", ["", "GC12", "GC-0123 4567", "A" * 21])
    async def test_confirmar_una_licencia_sin_forma_422(self, client: AsyncClient, licencia):
        """Given algo que no tiene forma de licencia, When se confirma, Then 422 de validación."""
        sesion = await _entra(client)

        response = await client.post(FICHA, json={"licence": licencia}, headers=sesion)

        assert response.status_code == 422

    async def test_no_soy_yo_olvida_la_ficha_y_deja_el_handicap(self, client: AsyncClient):
        """Given una ficha confirmada, When dice «No soy yo», Then se va la ficha y queda el hándicap."""
        sesion = await _entra(client)
        await client.post(FICHA, json={"licence": LICENCIA}, headers=sesion)

        response = await client.delete(FICHA, headers=sesion)

        assert response.status_code == 200, response.text
        assert response.json()["rfeg_licence"] is None
        assert response.json()["handicap"] == pytest.approx(19.2)
        yo = await client.get("/api/v1/auth/current-user", headers=sesion)
        assert yo.json()["rfeg_licence"] is None

    async def test_el_aviso_nace_encendido_y_se_guarda(self, client: AsyncClient):
        """Given un alta de España que la RFEG no tiene por nombre, When se relee, Then aviso pendiente."""
        sesion = await _entra(client)

        yo = await client.get(YO, headers=sesion)

        assert yo.json()["rfeg_record_pending"] is True

    async def test_confirmar_apaga_el_aviso_y_el_numero_baja(self, client: AsyncClient):
        """Given el aviso pendiente y sin hándicap, When confirma su ficha, Then el número baja uno."""
        sesion = await _entra(client)
        antes = await client.get(BADGE, headers=sesion)

        await client.post(FICHA, json={"licence": LICENCIA}, headers=sesion)

        despues = await client.get(BADGE, headers=sesion)
        yo = await client.get(YO, headers=sesion)
        # Sin hándicap y con el aviso contaba UNA; al confirmar deja de contar
        assert despues.json()["count"] == antes.json()["count"] - 1
        assert yo.json()["rfeg_record_pending"] is False

    async def test_no_estoy_federado_apaga_el_aviso_y_sobrevive_al_refresco(
        self, client: AsyncClient
    ):
        """Given el aviso pendiente, When dice «No estoy federado» y vuelve a entrar, Then sigue apagado."""
        sesion = await _entra(client)

        response = await client.post(NO_FEDERADO, headers=sesion)
        await client.post("/api/v1/handicaps/refresh-mine", headers=sesion)

        assert response.status_code == 200, response.text
        assert response.json()["rfeg_record_pending"] is False
        yo = await client.get(YO, headers=sesion)
        assert yo.json()["rfeg_record_pending"] is False

    async def test_el_boton_del_perfil_lo_vuelve_a_encender_aunque_de_404(
        self, client: AsyncClient
    ):
        """Given «No estoy federado», When pulsa actualizar y no aparece, Then 404 y aviso guardado."""
        sesion = await _entra(client)
        apagado = await client.post(NO_FEDERADO, headers=sesion)

        response = await client.post(
            "/api/v1/handicaps/update", json={"user_id": apagado.json()["id"]}, headers=sesion
        )

        assert response.status_code == 404
        yo = await client.get(YO, headers=sesion)
        assert yo.json()["rfeg_record_pending"] is True
