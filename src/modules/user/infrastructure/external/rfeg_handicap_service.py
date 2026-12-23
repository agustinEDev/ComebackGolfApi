"""
RFEG Handicap Service - Infrastructure Layer

Implementación concreta del servicio de hándicap usando el buscador de la RFEG.
Adaptador que encapsula la consulta al sistema de hándicaps de la Real
Federación Española de Golf.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import ClassVar, TypeVar

import httpx

from src.modules.user.domain.errors.handicap_errors import (
    HandicapServiceUnavailableError,
)
from src.modules.user.domain.services import nombre_federativo
from src.modules.user.domain.services.handicap_service import HandicapService
from src.modules.user.domain.value_objects.ficha_federativa import (
    FichaFederativa,
    LicenciaFederativaNoValidaError,
    normalizar_licencia,
)
from src.modules.user.domain.value_objects.handicap import Handicap

logger = logging.getLogger(__name__)

T = TypeVar("T")


class RFEGHandicapService(HandicapService):
    """
    Implementación concreta del servicio de hándicap usando la API de la RFEG.

    Este servicio consulta el buscador de la RFEG y extrae el hándicap del
    resultado cuyo nombre casa con el del jugador.

    Hasta el 21 sep 2026 eran dos peticiones: la portada, de la que se sacaba un
    token `coded_...`, y con él la API de `api.rfeg.es`. Ese día la federación
    retiró el token y su página de consulta pasó a llamar a un proxy público de
    su WordPress, sin autenticación, que devuelve el mismo documento
    (BE #340).

    La implementación está aislada en la capa de infraestructura,
    permitiendo cambiarla sin afectar la lógica de dominio.
    """

    # Constantes de configuración
    URL_BUSQUEDA = "https://rfegolf.es/wp-json/handicap-search/v1/search"

    # Resultados por consulta. Su página pide 5 para el desplegable; aquí se
    # piden algunos más porque se busca UNA ficha entre homónimos, y la que casa
    # puede no venir la primera.
    RESULTADOS_POR_CONSULTA = 10

    # La consulta se identifica como esta aplicación, salvo el Referer que exige
    # su cortafuegos (abajo). Antes imitaba un Safari llegando desde rfegolf.es
    # (Origin y Referer); su buscador respondía igual sin eso (medido el 20 oct
    # 2026), y hacerse pasar por su web empeora la posición legal ante la
    # federación. Se identifica como «CG», de Comeback Golf, sin el nombre entero
    # (hasta el 1 dic 2026, «RCF», decidido el 20 oct mientras se elegía uno).
    #
    # Desde el 1 dic 2026 su cortafuegos (CloudFront) responde 403 «Request
    # blocked» a toda consulta sin un Referer de rfegolf.es; el Origin solo no
    # basta. Se manda ese Referer y nada más de su web, con el User-Agent propio,
    # y se pide a la federación un acceso oficial (decisión de Agustín ese día).
    HEADERS: ClassVar[dict[str, str]] = {
        "User-Agent": "CG/1.0",
        "Referer": "https://rfegolf.es/",
    }

    def __init__(self, timeout: int = 10):
        """
        Inicializa el servicio de hándicap RFEG.

        Args:
            timeout: Tiempo máximo de espera para las peticiones HTTP (en segundos)
        """
        self._timeout = timeout

    @staticmethod
    def _normalizar_texto(texto: str) -> str:
        """
        Normaliza un texto eliminando acentos, caracteres diacríticos y espacios extra.

        Útil para búsquedas donde el servicio RFEG puede no encontrar nombres
        con acentos o espacios irregulares (ej: "  José   Pérez  " → "Jose Perez").

        Args:
            texto: Texto a normalizar

        Returns:
            Texto normalizado y limpio
        """
        return nombre_federativo.sin_diacriticos(texto)

    @classmethod
    def _normalizar_para_comparar(cls, texto: str) -> str:
        """
        Normaliza un nombre para compararlo, preservando la eñe.

        Se diferencia de `_normalizar_texto` en una cosa: mantiene la `ñ`. La eñe
        no es un acento, es una letra distinta, y `Peña` y `Pena` son dos
        apellidos, no dos grafías del mismo. Al comparar la respuesta de la RFEG
        eso importa: el hándicap que casa se persiste sin que nadie lo confirme
        (login, refresco masivo, generación de partidos) y alimenta el reparto de
        golpes, así que casar a dos personas distintas se propaga a los partidos.

        `_normalizar_texto` sigue siendo el correcto para construir la CONSULTA,
        donde quitar la eñe puede ayudar al buscador de la federación.

        Args:
            texto: Nombre a normalizar

        Returns:
            Nombre sin tildes ni espacios extra, pero con sus eñes intactas
        """
        # La regla vive en el dominio, con la de las fichas compatibles
        return nombre_federativo.normalizar_para_comparar(texto)

    async def search_handicap(self, full_name: str) -> float | None:
        """
        Busca el hándicap de un jugador en la RFEG.

        Una sola consulta: el buscador de la federación ya ignora los diacríticos
        —medido con cuatro pares de nombres, resultados idénticos con y sin
        tildes—, así que reintentar sin acentos gastaba una petición de más para
        recibir lo mismo. Que la grafía del jugador y la de la RFEG no coincidan
        lo resuelve `_buscar_en_api`, comparando normalizado contra normalizado.

        Args:
            full_name: Nombre completo del jugador (ej: "Juan Pérez García")

        Returns:
            Hándicap del jugador o None si no se encuentra

        Raises:
            HandicapServiceUnavailableError: Si el servicio no está disponible
        """
        return await self._sin_filtrar_errores(lambda: self._buscar_en_api(full_name))

    async def buscar_candidatos(self, full_name: str) -> list[FichaFederativa]:
        """
        Las fichas compatibles con el nombre del jugador, para que elija la suya.

        La misma consulta que `search_handicap` (el nombre tal cual), pero en vez
        de quedarse con la de nombre idéntico devuelve todas las que pueden ser
        suyas (`nombre_federativo.es_compatible`). Una ficha sin licencia no se
        ofrece: no habría con qué volver a encontrarla.

        Raises:
            HandicapServiceUnavailableError: Si el servicio no está disponible
        """

        async def buscar() -> list[FichaFederativa]:
            fichas = []
            for jugador in await self._consultar(full_name):
                ficha = self._ficha_de(jugador)
                if ficha is not None and nombre_federativo.es_compatible(full_name, ficha.nombre):
                    fichas.append(ficha)
            return fichas

        return await self._sin_filtrar_errores(buscar)

    async def buscar_por_licencia(self, licencia: str) -> FichaFederativa | None:
        """
        La ficha de esa licencia, o None si la federación no la devuelve.

        Su buscador encuentra por número de licencia (medido el 23 dic 2026:
        entera o solo el número, un único resultado). Aun así se comprueba que la
        licencia del resultado es EXACTAMENTE la pedida: es un buscador de texto,
        y lo que devuelva para una consulta parecida no puede acabar siendo el
        hándicap de otro.

        Raises:
            HandicapServiceUnavailableError: Si el servicio no está disponible
        """

        async def buscar() -> FichaFederativa | None:
            for jugador in await self._consultar(licencia):
                ficha = self._ficha_de(jugador)
                if ficha is not None and ficha.licencia == licencia:
                    return ficha
            return None

        return await self._sin_filtrar_errores(buscar)

    async def _sin_filtrar_errores(self, consulta: Callable[[], Awaitable[T]]) -> T:
        """
        Hace la consulta y convierte un fallo de red en servicio no disponible.

        Raises:
            HandicapServiceUnavailableError: Si la federación no responde o rechaza
        """
        try:
            return await consulta()

        except httpx.HTTPError as e:
            # Solo el tipo y el código: el texto de httpx lleva la URL de la búsqueda, con
            # el nombre del jugador (`?q=...`), y sin `from None` la traza de cualquier
            # log con exc_info=True lo escribiría igual (revisión de Q-BE-08, 18 nov 2026)
            respuesta = (
                getattr(e, "response", None) if isinstance(e, httpx.HTTPStatusError) else None
            )
            codigo = f" {respuesta.status_code}" if respuesta is not None else ""
            # Un rechazo (4xx) no se arregla solo: va como ERROR, que es lo que Sentry
            # convierte en incidencia. El 1 dic 2026 su cortafuegos bloqueó todas las
            # búsquedas con un 403 y no lo vimos, porque cada llamante lo apunta como
            # aviso. Una caída (5xx) o un tiempo agotado sí se arreglan solos y siguen
            # como estaban. Solo el código y quién respondió (`server`, `x-cache`:
            # CloudFront o su WordPress), nunca la URL ni el nombre
            codigo_http = getattr(respuesta, "status_code", None)
            if (
                respuesta is not None
                and isinstance(codigo_http, int)
                and httpx.codes.is_client_error(codigo_http)
            ):
                logger.error(
                    "La RFEG rechazó la búsqueda de hándicap: %s (server=%s, x-cache=%s)",
                    codigo_http,
                    respuesta.headers.get("server", "-"),
                    respuesta.headers.get("x-cache", "-"),
                )
            raise HandicapServiceUnavailableError(
                f"Error de conexión con el servicio RFEG: {type(e).__name__}{codigo}"
            ) from None

    @staticmethod
    def _extraer_jugadores(datos: object) -> list[dict]:
        """
        Valida la forma de la respuesta y devuelve los documentos de jugador.

        Todo lo que llega de la RFEG pasa por aquí. Leer la estructura a pelo
        (`datos["data"].get("hits")`) lanza `AttributeError` o `TypeError` en
        cuanto la federación devuelve otra forma, y esas excepciones no son
        `httpx.HTTPError`: se escapan de `search_handicap` y salen como un 500,
        cuando lo que de verdad ha pasado es que el servicio no responde lo
        acordado. Un contenedor con forma inesperada se trata como servicio no
        disponible; un elemento suelto que no encaja se descarta con un aviso,
        porque no invalida al resto de la respuesta.

        Args:
            datos: Cuerpo ya parseado de la respuesta de la RFEG

        Returns:
            Los documentos de jugador, o lista vacía si no hubo resultados

        Raises:
            HandicapServiceUnavailableError: Si la respuesta no tiene la forma
                documentada: {"data": {"hits": [{"document": {...}}]}}
        """

        def no_disponible(detalle: str) -> HandicapServiceUnavailableError:
            return HandicapServiceUnavailableError(
                f"La RFEG devolvió una respuesta con forma inesperada: {detalle}"
            )

        # El tipo, ANTES que el atajo de «vacío»: una lista vacía donde va un objeto no es
        # «no hay nadie», es otra forma de respuesta. Y «no hay nadie» ya no es inocuo:
        # enciende el aviso de la ficha federativa (ADR-070)
        if datos is None:
            return []
        if not isinstance(datos, dict):
            raise no_disponible(f"la raíz es {type(datos).__name__}, no un objeto")

        contenedor = datos.get("data")
        if contenedor is None:
            return []
        if not isinstance(contenedor, dict):
            raise no_disponible(f"'data' es {type(contenedor).__name__}, no un objeto")

        hits = contenedor.get("hits")
        if hits is None:
            return []
        if not isinstance(hits, list):
            raise no_disponible(f"'hits' es {type(hits).__name__}, no una lista")

        jugadores = []
        for hit in hits:
            if not isinstance(hit, dict):
                logger.warning("Resultado descartado, no es un objeto: %s", type(hit).__name__)
                continue
            jugador = hit.get("document") or {}
            if not isinstance(jugador, dict):
                logger.warning(
                    "Resultado descartado, 'document' no es un objeto: %s", type(jugador).__name__
                )
                continue
            jugadores.append(jugador)

        return jugadores

    async def _consultar(self, consulta: str) -> list[dict]:
        """
        Pregunta al buscador de la RFEG y devuelve los documentos de jugador.

        Args:
            consulta: Lo que se busca: un nombre o una licencia

        Raises:
            httpx.HTTPError: Si la petición falla (lo convierte quien llama)
            HandicapServiceUnavailableError: Si la respuesta no es la acordada
        """
        api_headers = {**self.HEADERS, "Accept": "application/json"}
        params: dict[str, str | int] = {"q": consulta, "size": self.RESULTADOS_POR_CONSULTA}

        async with httpx.AsyncClient() as client:
            response = await client.get(
                self.URL_BUSQUEDA,
                params=params,
                headers=api_headers,
                timeout=self._timeout,
            )
            response.raise_for_status()

            # Un 200 con cuerpo que no es JSON (una página de mantenimiento, por
            # ejemplo) significa que la federación no está respondiendo lo que dice
            # responder. Sin esto el error de parseo escapa del
            # `except httpx.HTTPError` y tumba el registro con un 500, en vez de
            # dejarlo seguir sin hándicap como promete su comentario.
            try:
                datos = response.json()
            except ValueError as e:
                raise HandicapServiceUnavailableError(
                    f"La RFEG devolvió una respuesta que no es JSON: {e}"
                ) from e

        return self._extraer_jugadores(datos)

    @staticmethod
    def _handicap_de(jugador: dict) -> float | None:
        """
        El hándicap del documento, o None si falta o no se puede leer.

        Llega como texto (`"18.0"`). Uno ilegible se descarta, pero con rastro:
        un cambio de formato al otro lado degradaría la búsqueda en silencio y no
        habría forma de saber por qué. Solo el tipo: el nombre y el valor son
        datos personales, y el log va a Render y a Sentry (SB-07)
        """
        handicap = jugador.get("handicap")
        if handicap is None:
            return None
        try:
            valor = float(handicap)
        except (TypeError, ValueError):
            logger.warning(
                "Hándicap no numérico en la respuesta de la RFEG: %s",
                type(handicap).__name__,
            )
            return None
        # Fuera del rango que admite el dominio (o NaN, que ninguna comparación acepta)
        # es tan ilegible como un texto: guardarlo lanzaría un error sin manejador
        if not Handicap.MIN_HANDICAP <= valor <= Handicap.MAX_HANDICAP:
            logger.warning("Hándicap fuera de rango en la respuesta de la RFEG")
            return None
        return valor

    @classmethod
    def _ficha_de(cls, jugador: dict) -> FichaFederativa | None:
        """La ficha del documento, o None si no trae licencia o nombre legibles."""
        licencia = jugador.get("guid_licence")
        nombre = jugador.get("full_name")
        if not isinstance(licencia, str) or not isinstance(nombre, str):
            return None
        try:
            # La que no tiene forma de licencia no se ofrece: no se podría confirmar
            licencia = normalizar_licencia(licencia)
        except LicenciaFederativaNoValidaError:
            return None
        if not nombre.strip():
            return None
        club = jugador.get("club_title")
        federacion = jugador.get("federation_title")
        return FichaFederativa(
            licencia=licencia,
            nombre=nombre.strip(),
            club=club.strip() if isinstance(club, str) and club.strip() else None,
            federacion=(
                federacion.strip() if isinstance(federacion, str) and federacion.strip() else None
            ),
            handicap=cls._handicap_de(jugador),
        )

    async def _buscar_en_api(self, full_name: str) -> float | None:
        """
        Realiza la búsqueda en el buscador de la RFEG.

        El nombre se envía tal como lo escribió el jugador y se compara contra las
        respuestas ya normalizado a ambos lados: la federación no normaliza lo que
        guarda —hay fichas con tildes, sin ellas y en mayúsculas y minúsculas
        mezcladas—, así que no hay grafía de la que fiarse.

        Args:
            full_name: Nombre completo del jugador

        Returns:
            Hándicap del primer resultado encontrado o None
        """
        # La comparación se hace sobre el texto normalizado a ambos lados: la
        # federación guarda unos nombres con tildes y otros sin ellas, y el jugador
        # puede escribirlos de cualquiera de las dos formas. Solo vale el nombre
        # IDÉNTICO: este hándicap se guarda sin que nadie lo confirme
        for jugador in await self._consultar(full_name):
            if not nombre_federativo.mismo_nombre(full_name, jugador.get("full_name") or ""):
                continue
            handicap = self._handicap_de(jugador)
            if handicap is not None:
                return handicap

        return None
