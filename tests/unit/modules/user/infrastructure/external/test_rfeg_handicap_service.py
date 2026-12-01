"""
Tests unitarios para RFEGHandicapService

Verifica la funcionalidad de normalización de texto para eliminar acentos.
"""

import unicodedata
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src.modules.user.domain.errors.handicap_errors import (
    HandicapServiceUnavailableError,
)
from src.modules.user.infrastructure.external.rfeg_handicap_service import (
    RFEGHandicapService,
)


class TestRFEGHandicapServiceNormalizacion:
    """Tests para la normalización de texto"""

    def test_normalizar_texto_con_acentos(self):
        """Debe eliminar acentos de caracteres españoles"""
        # Arrange & Act
        resultado = RFEGHandicapService._normalizar_texto("Agustín")

        # Assert
        assert resultado == "Agustin"

    def test_normalizar_texto_con_multiples_acentos(self):
        """Debe eliminar todos los acentos de un nombre completo"""
        # Arrange & Act
        resultado = RFEGHandicapService._normalizar_texto("José María López García")

        # Assert
        assert resultado == "Jose Maria Lopez Garcia"

    def test_normalizar_texto_sin_acentos(self):
        """No debe modificar texto que ya no tiene acentos"""
        # Arrange & Act
        resultado = RFEGHandicapService._normalizar_texto("Juan Carlos Perez")

        # Assert
        assert resultado == "Juan Carlos Perez"

    def test_normalizar_texto_con_enie(self):
        """Debe normalizar la ñ a n (NFD descompone todos los diacríticos)"""
        # Arrange & Act
        resultado = RFEGHandicapService._normalizar_texto("Peña")

        # Assert
        assert resultado == "Pena"

    def test_normalizar_texto_vacio(self):
        """Debe manejar string vacío"""
        # Arrange & Act
        resultado = RFEGHandicapService._normalizar_texto("")

        # Assert
        assert resultado == ""

    def test_normalizar_texto_con_dieresis(self):
        """Debe eliminar diéresis"""
        # Arrange & Act
        resultado = RFEGHandicapService._normalizar_texto("Güell")

        # Assert
        assert resultado == "Guell"

    def test_normalizar_texto_con_espacios_extra(self):
        """Debe eliminar espacios extra al principio, al final y entre palabras"""
        # Arrange & Act
        resultado = RFEGHandicapService._normalizar_texto("  José   Buela  Fernández  ")

        # Assert
        assert resultado == "Jose Buela Fernandez"


def respuesta_api(*jugadores: dict):
    """Falsea la respuesta de la API de búsqueda con los jugadores dados."""
    respuesta = MagicMock()
    respuesta.raise_for_status = MagicMock()
    respuesta.json = MagicMock(
        return_value={"data": {"hits": [{"document": j} for j in jugadores]}}
    )
    return respuesta


def respuesta_cruda(payload):
    """Falsea una respuesta de la API con el cuerpo JSON que se le pase tal cual."""
    respuesta = MagicMock()
    respuesta.raise_for_status = MagicMock()
    respuesta.json = MagicMock(return_value=payload)
    return respuesta


def cliente_que_devuelve(*respuestas):
    """Monta el AsyncClient falso que irá soltando `respuestas` en orden."""
    cliente = AsyncMock()
    cliente.get = AsyncMock(side_effect=list(respuestas))
    cliente.__aenter__ = AsyncMock(return_value=cliente)
    cliente.__aexit__ = AsyncMock(return_value=None)
    return cliente


class TestRFEGHandicapServiceBusqueda:
    """
    Tests de `search_handicap` de punta a punta, con la RFEG falseada.

    Cubren el hueco de la issue #268: la normalización estaba bien probada en el
    helper, pero el resultado se descartaba un paso después al comparar la
    respuesta en literal.
    """

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_encuentra_con_tildes_a_los_dos_lados(self, mock_client_class):
        """El jugador escribe su nombre con tildes y la RFEG lo guarda con tildes"""
        # Arrange
        cliente = cliente_que_devuelve(
            respuesta_api({"full_name": "AGUSTÍN ESTÉVEZ", "handicap": 15.4}),
        )
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Agustín Estévez")

        # Assert
        assert handicap == 15.4

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_encuentra_escribiendolo_sin_tildes(self, mock_client_class):
        """
        El jugador teclea su nombre sin tildes y la RFEG lo guarda con ellas.

        Este es el caso que la issue #268 da por roto: no había reintento, porque
        el nombre ya venía normalizado, y la única búsqueda comparaba en literal.
        """
        # Arrange
        cliente = cliente_que_devuelve(
            respuesta_api({"full_name": "AGUSTÍN ESTÉVEZ", "handicap": 15.4}),
        )
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Agustin Estevez")

        # Assert
        assert handicap == 15.4

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_encuentra_cuando_la_rfeg_responde_sin_tildes(self, mock_client_class):
        """El jugador escribe con tildes y la federación responde sin ellas"""
        # Arrange
        cliente = cliente_que_devuelve(
            respuesta_api({"full_name": "AGUSTIN ESTEVEZ", "handicap": 15.4}),
        )
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Agustín Estévez")

        # Assert
        assert handicap == 15.4

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_un_nombre_sin_tildes_sigue_funcionando(self, mock_client_class):
        """Sin tildes por ninguna parte, el comportamiento no cambia"""
        # Arrange
        cliente = cliente_que_devuelve(
            respuesta_api({"full_name": "JUAN LOPEZ", "handicap": 24.0}),
        )
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Juan Lopez")

        # Assert
        assert handicap == 24.0

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_no_casa_con_otro_jugador_de_los_resultados(self, mock_client_class):
        """
        Normalizar no puede aflojar la comparación más allá de los acentos.

        La búsqueda devuelve varios jugadores y ninguno es el buscado: el
        resultado debe seguir siendo None, no el hándicap del primero.
        """
        # Arrange
        cliente = cliente_que_devuelve(
            respuesta_api(
                {"full_name": "AGUSTÍN ESTÉVEZ GARCÍA", "handicap": 8.0},
                {"full_name": "AGUSTÍN ESTÉBAN", "handicap": 12.0},
            ),
        )
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Agustín Estévez")

        # Assert
        assert handicap is None

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_un_resultado_sin_nombre_no_rompe_la_busqueda(self, mock_client_class):
        """Un hit con `full_name` nulo se ignora en vez de reventar la búsqueda"""
        # Arrange
        cliente = cliente_que_devuelve(
            respuesta_api(
                {"full_name": None, "handicap": 3.0},
                {"full_name": "AGUSTÍN ESTÉVEZ", "handicap": 15.4},
            ),
        )
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Agustín Estévez")

        # Assert
        assert handicap == 15.4

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_manda_una_sola_consulta_con_el_nombre_tal_cual(self, mock_client_class):
        """
        Una búsqueda, no dos, y con el nombre sin tocar.

        El reintento sin acentos se retiró en la #295: medido contra la RFEG, su
        buscador devuelve resultados idénticos con y sin tildes, así que la segunda
        consulta gastaba una petición para recibir lo mismo — en el camino del
        login, que llama aquí en cada entrada.
        """
        # Arrange
        cliente = cliente_que_devuelve(respuesta_api())
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Agustín Estévez")

        # Assert
        assert handicap is None
        consultas = [
            llamada.kwargs["params"]["q"]
            for llamada in cliente.get.await_args_list
            if "params" in llamada.kwargs
        ]
        assert consultas == ["Agustín Estévez"]


class TestRFEGHandicapServiceComparacionConEnie:
    """
    La eñe se preserva al comparar respuestas, no al construir la consulta.

    `Peña` y `Pena` son dos apellidos distintos: casarlos escribiría el hándicap
    de otra persona, y sin confirmación humana en cuatro de los cinco flujos.
    """

    def test_conserva_la_enie_pero_quita_las_tildes(self):
        """Debe quitar tildes y dejar la eñe intacta"""
        # Arrange & Act
        resultado = RFEGHandicapService._normalizar_para_comparar("Ibáñez")

        # Assert
        assert resultado == "Ibañez"

    def test_distingue_pena_de_penia(self):
        """Los dos apellidos no pueden colapsar en el mismo texto"""
        # Arrange & Act
        con_enie = RFEGHandicapService._normalizar_para_comparar("Peña")
        sin_enie = RFEGHandicapService._normalizar_para_comparar("Pena")

        # Assert
        assert con_enie != sin_enie

    def test_reconoce_la_enie_ya_descompuesta(self):
        """
        Si la RFEG devuelve la eñe en NFD (n + tilde combinante) hay que
        componerla antes, o el borrado de diacríticos se la llevaría igual.
        """
        # Arrange
        enie_descompuesta = unicodedata.normalize("NFD", "Peña")

        # Act
        resultado = RFEGHandicapService._normalizar_para_comparar(enie_descompuesta)

        # Assert
        assert resultado == "Peña"

    def test_el_helper_original_sigue_quitando_la_enie(self):
        """`_normalizar_texto` no cambia; `_normalizar_para_comparar` se apoya en él"""
        # Arrange & Act
        resultado = RFEGHandicapService._normalizar_texto("Peña")

        # Assert
        assert resultado == "Pena"


class TestRFEGHandicapServiceBusquedaCasosLimite:
    """Casos límite de `search_handicap` salidos de la revisión de la #268"""

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_no_casa_pena_con_penia(self, mock_client_class):
        """Un `Pena` no puede llevarse el hándicap de un `Peña`"""
        # Arrange
        cliente = cliente_que_devuelve(
            respuesta_api({"full_name": "JUAN PEÑA GARCIA", "handicap": 8.0}),
        )
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Juan Pena Garcia")

        # Assert
        assert handicap is None

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_no_casa_penia_con_pena(self, mock_client_class):
        """Y al revés: un `Peña` tampoco se lleva el de un `Pena`"""
        # Arrange
        cliente = cliente_que_devuelve(
            respuesta_api({"full_name": "JUAN PENA GARCIA", "handicap": 8.0}),
        )
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Juan Peña García")

        # Assert
        assert handicap is None

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_encuentra_a_un_penia_de_verdad(self, mock_client_class):
        """Preservar la eñe no puede impedir encontrar a quien sí la lleva"""
        # Arrange
        cliente = cliente_que_devuelve(
            respuesta_api({"full_name": "JUAN PEÑA GARCÍA", "handicap": 8.0}),
        )
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Juan Peña Garcia")

        # Assert
        assert handicap == 8.0

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_un_handicap_no_numerico_no_provoca_un_500(self, mock_client_class):
        """
        Un hándicap ilegible debe quedarse en "no encontrado".

        `float("N/A")` lanza ValueError, que no captura el `except httpx.HTTPError`
        de `search_handicap`: escaparía del caso de uso como un 500.
        """
        # Arrange
        cliente = cliente_que_devuelve(
            respuesta_api({"full_name": "AGUSTÍN ESTÉVEZ", "handicap": "N/A"}),
        )
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Agustín Estévez")

        # Assert
        assert handicap is None

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_sigue_buscando_tras_un_handicap_ilegible(self, mock_client_class):
        """Un hit con hándicap ilegible no puede tapar al siguiente que sí vale"""
        # Arrange
        cliente = cliente_que_devuelve(
            respuesta_api(
                {"full_name": "AGUSTÍN ESTÉVEZ", "handicap": "15,4"},
                {"full_name": "AGUSTÍN ESTÉVEZ", "handicap": 15.4},
            ),
        )
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Agustín Estévez")

        # Assert
        assert handicap == 15.4

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_una_respuesta_que_no_es_json_es_servicio_no_disponible(self, mock_client_class):
        """
        Un 200 con una página de mantenimiento no puede salir como un 500.

        `response.json()` lanzaría `JSONDecodeError`, que escapa del
        `except httpx.HTTPError` de `search_handicap`. Los llamadores solo capturan
        `HandicapServiceError`, así que un registro se caería entero en vez de
        seguir sin hándicap, que es justo lo que su comentario promete.
        """
        # Arrange
        respuesta_html = MagicMock()
        respuesta_html.raise_for_status = MagicMock()
        respuesta_html.json = MagicMock(side_effect=ValueError("Expecting value"))
        cliente = cliente_que_devuelve(respuesta_html)
        mock_client_class.return_value = cliente

        # Act & Assert
        with pytest.raises(HandicapServiceUnavailableError):
            await RFEGHandicapService().search_handicap("Agustín Estévez")


class TestRFEGHandicapServiceFormaDeLaRespuesta:
    """
    La respuesta de la RFEG se valida antes de recorrerla.

    Tercer caso de la misma familia que la #268 ya cerró dos veces: una excepción
    que no es `httpx.HTTPError` se escapa de `search_handicap` y sale como un 500.
    Aquí la lectura se unificó en `_extraer_jugadores` en vez de seguir parcheando.
    """

    @pytest.mark.parametrize(
        ("payload", "motivo"),
        [
            (["data"], "la raíz es una lista"),
            ({"data": [{"hits": []}]}, "'data' es una lista"),
            ({"data": {"hits": {"document": {}}}}, "'hits' es un objeto"),
        ],
    )
    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_una_forma_inesperada_es_servicio_no_disponible(
        self, mock_client_class, payload, motivo
    ):
        """Una estructura que no reconocemos no puede decir 'no tiene hándicap'"""
        # Arrange
        cliente = cliente_que_devuelve(respuesta_cruda(payload))
        mock_client_class.return_value = cliente

        # Act & Assert
        with pytest.raises(HandicapServiceUnavailableError):
            await RFEGHandicapService().search_handicap("Agustín Estévez")

    @pytest.mark.parametrize("payload", [{}, {"data": None}, {"data": {}}])
    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_una_respuesta_vacia_sigue_siendo_no_encontrado(self, mock_client_class, payload):
        """Vacío no es lo mismo que mal formado: sigue siendo 'no encontrado'"""
        # Arrange
        cliente = cliente_que_devuelve(respuesta_cruda(payload))
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Agustín Estévez")

        # Assert
        assert handicap is None

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_un_resultado_suelto_mal_formado_no_tapa_a_los_demas(self, mock_client_class):
        """
        Un elemento que no encaja se descarta, no tumba la respuesta entera.

        Un hit malo no dice nada del resto, al contrario que un contenedor con
        otra forma, que sí significa que el contrato cambió.
        """
        # Arrange
        cliente = cliente_que_devuelve(
            respuesta_cruda(
                {
                    "data": {
                        "hits": [
                            "no soy un objeto",
                            {"document": "tampoco"},
                            {"document": {"full_name": "AGUSTÍN ESTÉVEZ", "handicap": 15.4}},
                        ]
                    }
                }
            ),
        )
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Agustín Estévez")

        # Assert
        assert handicap == 15.4


# Respuesta REAL del buscador de la RFEG, capturada el 21 sep 2026 (BE #340).
# Recortada a los campos que se leen y a los que dicen qué es cada cosa; el resto
# del documento (club, licencia, avatar...) viaja igual y se ignora.
RESPUESTA_REAL_RFEG = {
    "data": {
        "facet_counts": [],
        "found": 1,
        "hits": [
            {
                "document": {
                    "club_title": "CAMPO DE GOLF MEIS (CLUB CHAN DO FENTO)",
                    "competition_name": "ESTEVEZ DOMINGUEZ, AGUSTIN",
                    "date_hdc_updated_at": "2026-08-07",
                    "full_name": "AGUSTIN ESTEVEZ DOMINGUEZ",
                    "handicap": "18.0",
                    "id": "FED-357489",
                    "level_code": "M",
                }
            }
        ],
        "out_of": 446534,
        "page": 1,
        "request_params": {
            "collection_name": "global_search_handicap",
            "per_page": 10,
            "q": "agustin estevez dominguez",
        },
        "search_cutoff": False,
        "search_time_ms": 3,
    },
    "message": "ok",
    "status": True,
}


class TestRFEGHandicapServiceBuscadorNuevo:
    """
    El buscador que la RFEG estrenó el 21 sep 2026 (BE #340).

    El token `coded_...` que se sacaba de la portada desapareció, y con él el
    camino portada -> token -> api.rfeg.es. Su página de consulta llama ahora a
    un proxy público de WordPress, sin token, que devuelve el mismo documento.
    """

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_una_sola_peticion_al_buscador_nuevo_y_sin_token(self, mock_client_class):
        """
        S1: un GET, al proxy de WordPress, sin cabecera de autorización.

        Antes eran dos (la portada y la búsqueda), y el login esperaba a las dos.
        """
        # Arrange
        cliente = cliente_que_devuelve(respuesta_cruda(RESPUESTA_REAL_RFEG))
        mock_client_class.return_value = cliente

        # Act
        await RFEGHandicapService().search_handicap("Agustín Estévez Domínguez")

        # Assert
        assert cliente.get.await_count == 1
        llamada = cliente.get.await_args
        assert llamada.args[0] == "https://rfegolf.es/wp-json/handicap-search/v1/search"
        assert llamada.kwargs["params"]["q"] == "Agustín Estévez Domínguez"
        assert "Authorization" not in llamada.kwargs["headers"]

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_lee_el_handicap_de_la_respuesta_real(self, mock_client_class):
        """S2: con lo que devuelve de verdad, el hándicap (que llega como texto) sale."""
        # Arrange
        cliente = cliente_que_devuelve(respuesta_cruda(RESPUESTA_REAL_RFEG))
        mock_client_class.return_value = cliente

        # Act
        handicap = await RFEGHandicapService().search_handicap("Agustín Estévez Domínguez")

        # Assert
        assert handicap == 18.0

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_si_no_contesta_a_tiempo_es_servicio_no_disponible(self, mock_client_class):
        """
        S3: el 21 sep tardó 45-60 s en contestar. Eso es "no disponible",
        no "no tiene hándicap".
        """
        # Arrange
        cliente = cliente_que_devuelve(httpx.ReadTimeout("The read operation timed out"))
        mock_client_class.return_value = cliente

        # Act & Assert
        with pytest.raises(HandicapServiceUnavailableError):
            await RFEGHandicapService().search_handicap("Agustín Estévez Domínguez")

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_un_error_http_es_servicio_no_disponible(self, mock_client_class):
        """S4: un 503 de su WordPress tampoco puede leerse como "no encontrado"."""
        # Arrange
        respuesta = MagicMock()
        respuesta.raise_for_status = MagicMock(
            side_effect=httpx.HTTPStatusError(
                "503 Service Unavailable", request=MagicMock(), response=MagicMock()
            )
        )
        cliente = cliente_que_devuelve(respuesta)
        mock_client_class.return_value = cliente

        # Act & Assert
        with pytest.raises(HandicapServiceUnavailableError):
            await RFEGHandicapService().search_handicap("Agustín Estévez Domínguez")


class TestRFEGHandicapServiceCabeceras:
    """
    La consulta a la RFEG se identifica como esta aplicación, salvo el Referer
    que exige su cortafuegos.

    Antes imitaba un Safari que llegaba desde `rfegolf.es` (Origin y Referer). No
    hacía falta —medido el 20 oct 2026, su buscador responde igual sin esas
    cabeceras— y hacerse pasar por su propia web empeora la posición legal ante
    la federación (auditoría legal del 20 oct 2026). Desde el 1 dic 2026 su
    cortafuegos exige el Referer: se manda solo ese, con el User-Agent propio, y
    se pide a la federación un acceso oficial (decisión de Agustín ese día).
    """

    @staticmethod
    async def _cabeceras_enviadas(mock_client_class):
        cliente = cliente_que_devuelve(respuesta_api())
        mock_client_class.return_value = cliente
        await RFEGHandicapService().search_handicap("Agustín Estévez")
        return cliente.get.await_args.kwargs["headers"]

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_no_dice_venir_de_la_web_de_la_rfeg(self, mock_client_class):
        """R1: sin cabecera Origin."""
        cabeceras = await self._cabeceras_enviadas(mock_client_class)
        assert "Origin" not in cabeceras

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_buscar_handicap_cualquier_jugador_envia_referer_de_rfegolf(
        self, mock_client_class
    ):
        """
        R2: Referer de la portada de la RFEG, y nada más de su web.

        Given: Una búsqueda de hándicap cualquiera
        When: Se consulta el buscador de la RFEG
        Then: La petición lleva `Referer: https://rfegolf.es/`

        Desde el 1 dic 2026 su cortafuegos (CloudFront) responde 403 «Request
        blocked» a toda consulta del buscador sin un Referer de rfegolf.es, diga lo
        que diga el User-Agent; el Origin solo no basta (medido ese día). Es lo
        mínimo que piden: el resto sigue diciendo que somos nosotros (R3).
        """
        cabeceras = await self._cabeceras_enviadas(mock_client_class)
        assert cabeceras["Referer"] == "https://rfegolf.es/"

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_se_identifica_como_la_aplicacion_y_no_como_un_navegador(self, mock_client_class):
        """R3: el User-Agent dice CG (Comeback Golf, sin el nombre entero) y no imita a un navegador."""
        cabeceras = await self._cabeceras_enviadas(mock_client_class)
        agente = cabeceras["User-Agent"]
        assert agente == "CG/1.0"
        assert "RyderCup" not in agente
        assert "Safari" not in agente
        assert "Mozilla" not in agente

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_buscar_handicap_cualquier_jugador_envia_solo_las_cabeceras_minimas(
        self, mock_client_class
    ):
        """
        R5: ni una cabecera más que las de R2-R4.

        Given: Una búsqueda de hándicap cualquiera
        When: Se consulta el buscador de la RFEG
        Then: Solo van User-Agent, Referer y Accept: nada más que imite a su web
            o a un navegador (`Sec-Fetch-*`, `Origin`...) sin que se decida aposta
        """
        cabeceras = await self._cabeceras_enviadas(mock_client_class)
        assert set(cabeceras) == {"User-Agent", "Referer", "Accept"}

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_sigue_pidiendo_la_respuesta_en_json(self, mock_client_class):
        """R4: lo que ya funcionaba se queda igual."""
        cabeceras = await self._cabeceras_enviadas(mock_client_class)
        assert cabeceras["Accept"] == "application/json"


def respuesta_con_codigo(codigo: int, cabeceras: dict[str, str] | None = None):
    """Una respuesta de la RFEG que `raise_for_status` convierte en error HTTP."""
    request = httpx.Request(
        "GET", "https://rfegolf.es/wp-json/handicap-search/v1/search?q=Agustin+Estevez"
    )
    real = httpx.Response(codigo, headers=cabeceras or {}, request=request)
    respuesta = MagicMock()
    respuesta.raise_for_status = MagicMock(
        side_effect=httpx.HTTPStatusError(f"{codigo}", request=request, response=real)
    )
    return respuesta


class TestRFEGHandicapServiceRechazoEnSentry:
    """
    Un rechazo de la RFEG sale como ERROR, que es lo que Sentry convierte en
    incidencia (1 dic 2026).

    Ese día su cortafuegos bloqueó todas las búsquedas con un 403 y no lo vimos:
    cada fallo quedaba como aviso, y Sentry solo levanta incidencias con los
    errores. Un rechazo (4xx) no se arregla solo; una caída (5xx) o un tiempo
    agotado sí, y siguen como estaban.

    | caso | qué devuelve la RFEG           | ERROR en el log |
    |------|--------------------------------|-----------------|
    | E1   | 403 de CloudFront              | sí, con server y x-cache |
    | E2   | 429                            | sí              |
    | E3   | 503                            | no              |
    | E4   | tiempo agotado                 | no              |
    | E5   | cualquiera de los anteriores   | lanza HandicapServiceUnavailableError |
    """

    @staticmethod
    def _errores(caplog) -> list[str]:
        return [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_buscar_handicap_bloqueo_403_registra_error_sin_datos_personales(
        self, mock_client_class, caplog
    ):
        """
        E1, E5
        Given: El cortafuegos de la RFEG responde 403
        When: Se busca un hándicap
        Then: Queda UN error con el código y quién respondió, sin nombre ni URL, y
            se lanza el error de servicio no disponible
        """
        mock_client_class.return_value = cliente_que_devuelve(
            respuesta_con_codigo(403, {"server": "CloudFront", "x-cache": "Error from cloudfront"})
        )

        with caplog.at_level("ERROR"), pytest.raises(HandicapServiceUnavailableError):
            await RFEGHandicapService().search_handicap("Agustín Estévez")

        errores = self._errores(caplog)
        assert len(errores) == 1
        assert "403" in errores[0]
        assert "CloudFront" in errores[0]
        assert "Error from cloudfront" in errores[0]
        for dato_personal in ("Agust", "Estevez", "Estévez", "q=", "rfegolf.es/wp-json"):
            assert dato_personal not in errores[0]

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_buscar_handicap_rechazo_429_registra_error(self, mock_client_class, caplog):
        """
        E2
        Given: La RFEG responde 429 (demasiadas peticiones)
        When: Se busca un hándicap
        Then: Queda un error: es un rechazo, no algo pasajero
        """
        mock_client_class.return_value = cliente_que_devuelve(respuesta_con_codigo(429))

        with caplog.at_level("ERROR"), pytest.raises(HandicapServiceUnavailableError):
            await RFEGHandicapService().search_handicap("Agustín Estévez")

        assert len(self._errores(caplog)) == 1

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_buscar_handicap_caida_503_no_registra_error(self, mock_client_class, caplog):
        """
        E3, E5
        Given: Su servidor responde 503
        When: Se busca un hándicap
        Then: Sin error en el log (es pasajero), y se lanza el de servicio no disponible
        """
        mock_client_class.return_value = cliente_que_devuelve(respuesta_con_codigo(503))

        with caplog.at_level("ERROR"), pytest.raises(HandicapServiceUnavailableError):
            await RFEGHandicapService().search_handicap("Agustín Estévez")

        assert self._errores(caplog) == []

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_buscar_handicap_tiempo_agotado_no_registra_error(
        self, mock_client_class, caplog
    ):
        """
        E4, E5
        Given: La RFEG no contesta a tiempo
        When: Se busca un hándicap
        Then: Sin error en el log, y se lanza el de servicio no disponible
        """
        mock_client_class.return_value = cliente_que_devuelve(httpx.ReadTimeout("timed out"))

        with caplog.at_level("ERROR"), pytest.raises(HandicapServiceUnavailableError):
            await RFEGHandicapService().search_handicap("Agustín Estévez")

        assert self._errores(caplog) == []


class TestRFEGHandicapServiceSinDatosPersonalesEnElLog:
    """
    Los avisos de una respuesta rara dicen QUÉ forma tenía, no de quién era (SB-07).

    El log va a Render y a las migas de Sentry: un nombre o un hándicap de la
    federación no tiene que acabar ahí. Para saber que el formato cambió basta el tipo.
    """

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_un_handicap_ilegible_no_deja_el_nombre_ni_el_valor(
        self, mock_client_class, caplog
    ):
        """
        Given: La RFEG devuelve al jugador buscado con un hándicap que no es un número
        When: Se busca su hándicap
        Then: Queda un aviso, sin su nombre ni el valor recibido
        """
        mock_client_class.return_value = cliente_que_devuelve(
            respuesta_api({"full_name": "AGUSTÍN ESTÉVEZ", "handicap": "SECRETO-15,4"}),
        )

        with caplog.at_level("WARNING"):
            await RFEGHandicapService().search_handicap("Agustín Estévez")

        assert caplog.records, "el formato raro tiene que dejar rastro"
        texto = caplog.text.upper()
        assert "ESTÉVEZ" not in texto
        assert "SECRETO" not in texto

    @patch("src.modules.user.infrastructure.external.rfeg_handicap_service.httpx.AsyncClient")
    async def test_un_resultado_mal_formado_no_deja_su_contenido(self, mock_client_class, caplog):
        """
        Given: Resultados que no son objetos, uno con el nombre de alguien dentro
        When: Se busca un hándicap
        Then: Quedan avisos, sin el contenido de esos resultados
        """
        mock_client_class.return_value = cliente_que_devuelve(
            respuesta_cruda(
                {
                    "data": {
                        "hits": [
                            "PEPE PÉREZ 12,3",
                            {"document": "MARÍA LÓPEZ 8,1"},
                        ]
                    }
                }
            ),
        )

        with caplog.at_level("WARNING"):
            await RFEGHandicapService().search_handicap("Agustín Estévez")

        assert len(caplog.records) >= 2
        texto = caplog.text.upper()
        assert "PÉREZ" not in texto
        assert "LÓPEZ" not in texto
