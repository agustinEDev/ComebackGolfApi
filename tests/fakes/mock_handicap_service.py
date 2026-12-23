"""
Mock Handicap Service - doble de prueba

Implementación mock del servicio de hándicap para testing.
Permite configurar respuestas predefinidas sin hacer llamadas HTTP reales.
"""

from src.modules.user.domain.services import nombre_federativo
from src.modules.user.domain.services.handicap_service import HandicapService
from src.modules.user.domain.value_objects.ficha_federativa import FichaFederativa


class MockHandicapService(HandicapService):
    """
    Implementación mock para testing.

    Permite configurar un diccionario de nombres -> hándicaps
    para simular diferentes escenarios de prueba sin depender
    del servicio externo de la RFEG.

    Examples:
        >>> # Crear mock con hándicaps específicos
        >>> service = MockHandicapService(
        ...     handicaps={"Juan Pérez": 15.0, "María García": 20.5}
        ... )
        >>> await service.search_handicap("Juan Pérez")
        15.0

        >>> # Crear mock con hándicap por defecto
        >>> service = MockHandicapService(default=18.0)
        >>> await service.search_handicap("Cualquier Nombre")
        18.0
    """

    def __init__(
        self,
        handicaps: dict[str, float] | None = None,
        default: float | None = 15.0,
        fichas: list[FichaFederativa] | None = None,
    ):
        """
        Inicializa el servicio mock.

        Args:
            handicaps: Diccionario de nombre completo -> hándicap
            default: Hándicap por defecto si el nombre no está en el diccionario
                    Si es None, devuelve None cuando no encuentra el nombre
        """
        self._handicaps = handicaps or {}
        self._default = default
        # Las fichas que «tiene la federación», para los candidatos y la licencia
        self._fichas = fichas or []
        self.licencias_consultadas: list[str] = []

    async def search_handicap(self, full_name: str) -> float | None:
        """
        Devuelve el hándicap configurado para ese nombre.

        Args:
            full_name: Nombre completo del jugador

        Returns:
            Hándicap del jugador si está configurado,
            el valor por defecto si no está, o None
        """
        return self._handicaps.get(full_name, self._default)

    async def buscar_candidatos(self, full_name: str) -> list[FichaFederativa]:
        """Las fichas configuradas que son compatibles con ese nombre, como la real."""
        return [f for f in self._fichas if nombre_federativo.es_compatible(full_name, f.nombre)]

    async def buscar_por_licencia(self, licencia: str) -> FichaFederativa | None:
        """La ficha configurada con esa licencia, o None."""
        self.licencias_consultadas.append(licencia)
        return next((f for f in self._fichas if f.licencia == licencia), None)
