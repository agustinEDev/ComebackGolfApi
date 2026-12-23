"""
Las dos consultas nuevas a la RFEG: las fichas compatibles con un nombre y la
ficha de una licencia (23 dic 2026).
"""

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src.modules.user.domain.errors.handicap_errors import HandicapServiceUnavailableError
from src.modules.user.infrastructure.external.rfeg_handicap_service import RFEGHandicapService

CLIENTE = "src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient"
LICENCIA = "GC01234567"


def _documento(**cambios) -> dict:
    documento = {
        "full_name": "LUCAS MARIA PRADO TORRES CALVO",
        "guid_licence": LICENCIA,
        "handicap": "19.2",
        "club_title": "CLUB DE GOLF DE PRUEBA",
        "federation_title": "FEDERACIÓN GALLEGA DE GOLF",
    }
    documento.update(cambios)
    return documento


def _cliente(*documentos: dict, lanza: Exception | None = None):
    respuesta = MagicMock()
    respuesta.raise_for_status = MagicMock()
    respuesta.json = MagicMock(
        return_value={"data": {"hits": [{"document": d} for d in documentos]}}
    )
    cliente = AsyncMock()
    cliente.get = AsyncMock(side_effect=lanza) if lanza else AsyncMock(return_value=respuesta)
    cliente.__aenter__ = AsyncMock(return_value=cliente)
    cliente.__aexit__ = AsyncMock(return_value=None)
    return cliente


class TestBuscarCandidatos:
    @patch(CLIENTE)
    async def test_candidatos_segundo_nombre_y_guion_devuelve_la_ficha(self, mock_client_class):
        """Given el caso real, When se piden candidatos, Then viene su ficha con todos sus datos."""
        mock_client_class.return_value = _cliente(_documento())

        fichas = await RFEGHandicapService().buscar_candidatos("Lucas Prado-Torres Calvo")

        assert len(fichas) == 1
        ficha = fichas[0]
        assert ficha.licencia == LICENCIA
        assert ficha.nombre == "LUCAS MARIA PRADO TORRES CALVO"
        assert ficha.club == "CLUB DE GOLF DE PRUEBA"
        assert ficha.federacion == "FEDERACIÓN GALLEGA DE GOLF"
        assert ficha.handicap == pytest.approx(19.2)

    @patch(CLIENTE)
    async def test_candidatos_search_handicap_sigue_sin_asignarla_sola(self, mock_client_class):
        """Given la misma respuesta, When se busca el hándicap por nombre, Then sigue sin casar."""
        mock_client_class.return_value = _cliente(_documento())

        assert await RFEGHandicapService().search_handicap("Lucas Prado-Torres Calvo") is None

    @patch(CLIENTE)
    async def test_candidatos_solo_las_compatibles_y_en_su_orden(self, mock_client_class):
        """Given homónimos y fichas ajenas, When se piden candidatos, Then solo las compatibles."""
        mock_client_class.return_value = _cliente(
            _documento(full_name="LUCAS PRADO VEGA", guid_licence="CM00000001"),
            _documento(full_name="PRADO TORRES CALVO, LUCAS", guid_licence="CM00000002"),
            _documento(),
            _documento(full_name="MARTA PRADO TORRES CALVO", guid_licence="CM00000003"),
        )

        fichas = await RFEGHandicapService().buscar_candidatos("Lucas Prado-Torres Calvo")

        assert [f.licencia for f in fichas] == ["CM00000002", LICENCIA]

    @patch(CLIENTE)
    async def test_candidatos_manda_el_nombre_tal_cual_en_una_sola_consulta(
        self, mock_client_class
    ):
        """Given un nombre, When se piden candidatos, Then una petición con ese nombre."""
        cliente = _cliente(_documento())
        mock_client_class.return_value = cliente

        await RFEGHandicapService().buscar_candidatos("Lucas Prado-Torres Calvo")

        assert cliente.get.await_count == 1
        assert cliente.get.await_args.kwargs["params"]["q"] == "Lucas Prado-Torres Calvo"

    @pytest.mark.parametrize(
        "cambios",
        [
            {"guid_licence": None},
            {"guid_licence": "   "},
            {"guid_licence": 12345},
            {"full_name": None},
        ],
    )
    @patch(CLIENTE)
    async def test_candidatos_ficha_sin_licencia_o_sin_nombre_no_se_ofrece(
        self, mock_client_class, cambios
    ):
        """Given una ficha sin licencia o sin nombre legibles, When se piden candidatos, Then no sale."""
        mock_client_class.return_value = _cliente(_documento(**cambios))

        assert await RFEGHandicapService().buscar_candidatos("Lucas Prado-Torres Calvo") == []

    @patch(CLIENTE)
    async def test_candidatos_handicap_ilegible_se_ofrece_sin_handicap(self, mock_client_class):
        """Given un hándicap que no es un número, When se piden candidatos, Then la ficha sale sin él."""
        mock_client_class.return_value = _cliente(_documento(handicap="N/D", club_title=" "))

        fichas = await RFEGHandicapService().buscar_candidatos("Lucas Prado-Torres Calvo")

        assert len(fichas) == 1
        assert fichas[0].handicap is None
        assert fichas[0].club is None

    @patch(CLIENTE)
    async def test_candidatos_licencia_en_minusculas_sale_normalizada(self, mock_client_class):
        """Given una licencia en minúsculas con espacios, When se piden candidatos, Then sale limpia."""
        mock_client_class.return_value = _cliente(_documento(guid_licence=" gc01234567 "))

        fichas = await RFEGHandicapService().buscar_candidatos("Lucas Prado-Torres Calvo")

        assert fichas[0].licencia == LICENCIA

    @patch(CLIENTE)
    async def test_candidatos_sin_resultados_lista_vacia(self, mock_client_class):
        """Given una respuesta sin resultados, When se piden candidatos, Then lista vacía."""
        mock_client_class.return_value = _cliente()

        assert await RFEGHandicapService().buscar_candidatos("Lucas Prado-Torres Calvo") == []

    @patch(CLIENTE)
    async def test_candidatos_rfeg_caida_es_servicio_no_disponible(self, mock_client_class):
        """Given la RFEG sin contestar, When se piden candidatos, Then servicio no disponible, sin el nombre."""
        mock_client_class.return_value = _cliente(lanza=httpx.ConnectTimeout("tarda"))

        with pytest.raises(HandicapServiceUnavailableError) as error:
            await RFEGHandicapService().buscar_candidatos("Lucas Prado-Torres Calvo")

        assert "Lucas" not in str(error.value)


class TestBuscarPorLicencia:
    @patch(CLIENTE)
    async def test_licencia_encontrada_devuelve_su_ficha(self, mock_client_class):
        """Given una licencia que la RFEG tiene, When se busca, Then su ficha con su hándicap."""
        cliente = _cliente(_documento())
        mock_client_class.return_value = cliente

        ficha = await RFEGHandicapService().buscar_por_licencia(LICENCIA)

        assert ficha is not None
        assert ficha.handicap == pytest.approx(19.2)
        assert cliente.get.await_args.kwargs["params"]["q"] == LICENCIA

    @patch(CLIENTE)
    async def test_licencia_parecida_de_otro_no_vale(self, mock_client_class):
        """Given un resultado con OTRA licencia, When se busca, Then no se toma por la pedida."""
        mock_client_class.return_value = _cliente(_documento(guid_licence="GC01234568"))

        assert await RFEGHandicapService().buscar_por_licencia(LICENCIA) is None

    @patch(CLIENTE)
    async def test_licencia_entre_varios_resultados_se_queda_con_la_exacta(self, mock_client_class):
        """Given varios resultados, When se busca, Then la de licencia idéntica, no la primera."""
        mock_client_class.return_value = _cliente(
            _documento(guid_licence="GC01234568", handicap="3.0"), _documento()
        )

        ficha = await RFEGHandicapService().buscar_por_licencia(LICENCIA)

        assert ficha is not None
        assert ficha.handicap == pytest.approx(19.2)

    @patch(CLIENTE)
    async def test_licencia_que_ya_no_esta_devuelve_none(self, mock_client_class):
        """Given una licencia que la RFEG no devuelve, When se busca, Then None."""
        mock_client_class.return_value = _cliente()

        assert await RFEGHandicapService().buscar_por_licencia(LICENCIA) is None

    @patch(CLIENTE)
    async def test_licencia_con_handicap_ilegible_devuelve_ficha_sin_handicap(
        self, mock_client_class, caplog
    ):
        """Given un hándicap ilegible, When se busca, Then ficha sin hándicap y rastro sin datos."""
        mock_client_class.return_value = _cliente(_documento(handicap="N/D"))

        ficha = await RFEGHandicapService().buscar_por_licencia(LICENCIA)

        assert ficha is not None
        assert ficha.handicap is None
        assert "Hándicap no numérico" in caplog.text
        assert "N/D" not in caplog.text
        assert "LUCAS" not in caplog.text

    @patch(CLIENTE)
    async def test_licencia_rfeg_caida_es_servicio_no_disponible(self, mock_client_class):
        """Given la RFEG sin contestar, When se busca, Then servicio no disponible, sin la licencia."""
        mock_client_class.return_value = _cliente(lanza=httpx.ConnectTimeout("tarda"))

        with pytest.raises(HandicapServiceUnavailableError) as error:
            await RFEGHandicapService().buscar_por_licencia(LICENCIA)

        assert LICENCIA not in str(error.value)


@pytest.mark.parametrize("handicap", ["NaN", "inf", "-inf", "60.0", "-10.1", "1e400"])
async def test_un_handicap_fuera_de_rango_es_tan_ilegible_como_un_texto(handicap):
    """Given una ficha con un hándicap que el dominio no admite, When se lee, Then va sin hándicap."""
    with patch(CLIENTE, return_value=_cliente(_documento(handicap=handicap))):
        ficha = await RFEGHandicapService().buscar_por_licencia(LICENCIA)

    assert ficha is not None
    assert ficha.handicap is None


@pytest.mark.parametrize("handicap", ["-10.0", "0", "54.0"])
async def test_los_extremos_del_rango_si_se_leen(handicap):
    """Given una ficha con un hándicap en el borde del rango, When se lee, Then se conserva."""
    with patch(CLIENTE, return_value=_cliente(_documento(handicap=handicap))):
        ficha = await RFEGHandicapService().buscar_por_licencia(LICENCIA)

    assert ficha.handicap == pytest.approx(float(handicap))


@pytest.mark.parametrize("licencia", ["cm-07 034", "GC123", "G" * 21, "GC0123456Ñ"])
async def test_una_licencia_sin_forma_de_licencia_no_se_ofrece(licencia):
    """Given una ficha cuya licencia no se podría confirmar, When se piden candidatas, Then no sale."""
    with patch(CLIENTE, return_value=_cliente(_documento(guid_licence=licencia))):
        fichas = await RFEGHandicapService().buscar_candidatos("Lucas Prado-Torres Calvo")

    assert fichas == []


async def test_la_licencia_en_minusculas_se_ofrece_normalizada():
    """Given una ficha con la licencia en minúsculas y espacios, When se piden candidatas, Then en mayúsculas."""
    with patch(CLIENTE, return_value=_cliente(_documento(guid_licence=" gc01234567 "))):
        fichas = await RFEGHandicapService().buscar_candidatos("Lucas Prado-Torres Calvo")

    assert [f.licencia for f in fichas] == [LICENCIA]


def _cliente_que_responde(cuerpo):
    cliente = _cliente()
    cliente.get.return_value.json = MagicMock(return_value=cuerpo)
    return cliente


@pytest.mark.parametrize("cuerpo", [[], {"data": []}, {"data": {"hits": {}}}, {"data": ""}, ""])
async def test_un_contenedor_vacio_de_otro_tipo_no_es_no_hay_nadie(cuerpo):
    """Given una respuesta con otra forma (aunque vacía), When se busca, Then la RFEG no está disponible: no «no le tiene»."""
    with (
        patch(CLIENTE, return_value=_cliente_que_responde(cuerpo)),
        pytest.raises(HandicapServiceUnavailableError),
    ):
        await RFEGHandicapService().buscar_por_licencia(LICENCIA)


@pytest.mark.parametrize("cuerpo", [{"data": {"hits": []}}, {"data": {}}, {"data": None}, {}])
async def test_un_resultado_vacio_legitimo_sigue_siendo_no_hay_nadie(cuerpo):
    """Given una respuesta bien formada sin resultados, When se busca, Then no hay ficha."""
    with patch(CLIENTE, return_value=_cliente_que_responde(cuerpo)):
        assert await RFEGHandicapService().buscar_por_licencia(LICENCIA) is None
