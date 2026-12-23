"""
Handicap Service Interface - Domain Layer

Define el contrato para servicios de búsqueda de hándicap.
Similar a PasswordHasher, esta es una abstracción que vive en el dominio
pero se implementa en infraestructura.
"""

from abc import ABC, abstractmethod

from src.modules.user.domain.value_objects.ficha_federativa import FichaFederativa


class HandicapService(ABC):
    """
    Servicio de dominio para búsqueda de hándicap.

    Define el contrato que debe cumplir cualquier implementación.
    Esto permite tener múltiples implementaciones (RFEG, EGA, Mock)
    sin que el dominio dependa de detalles de infraestructura.

    Implementaciones esperadas:
    - RFEGHandicapService: Busca en la API de la RFEG
    - MockHandicapService: doble de prueba (tests/fakes)
    """

    @abstractmethod
    async def search_handicap(self, full_name: str) -> float | None:
        """
        Busca el hándicap de un jugador por su nombre completo.

        Args:
            full_name: Nombre completo del jugador (ej: "Juan Pérez García")

        Returns:
            El hándicap si se encuentra, None si no existe.

        Raises:
            HandicapServiceError: Si hay un error en la búsqueda.
            HandicapServiceUnavailableError: Si el servicio no está disponible.
        """

    @abstractmethod
    async def buscar_candidatos(self, full_name: str) -> list[FichaFederativa]:
        """
        Las fichas que pueden ser la del jugador, para que él diga cuál es.

        Son las compatibles con su nombre (`nombre_federativo.es_compatible`),
        incluida la de nombre idéntico si la hay. Ninguna se le asigna sola.

        Args:
            full_name: Nombre legal del jugador

        Returns:
            Las fichas compatibles, en el orden de la federación; vacía si no hay.

        Raises:
            HandicapServiceUnavailableError: Si el servicio no está disponible.
        """

    @abstractmethod
    async def buscar_por_licencia(self, licencia: str) -> FichaFederativa | None:
        """
        La ficha de esa licencia, o None si la federación no la tiene.

        Args:
            licencia: Licencia federativa ya normalizada (ej: "GC01234567")

        Raises:
            HandicapServiceUnavailableError: Si el servicio no está disponible.
        """
