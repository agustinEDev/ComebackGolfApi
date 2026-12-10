"""Puerto: publicar en el feed los logros de una vuelta terminada."""

from abc import ABC, abstractmethod
from datetime import datetime

from src.modules.user.domain.value_objects.user_id import UserId


class RoundAchievementsPublisherInterface(ABC):
    """
    Lo que `quick_match` necesita del feed social, sin depender de el.

    El record personal se mide al publicar, con el diferencial de cada vuelta y
    su dia (23 oct 2026): ya no hace falta preguntar nada antes de cerrar.
    """

    @abstractmethod
    async def publish(
        self,
        quick_match_id: str,
        published_at: datetime | None = None,
        finished_by: UserId | None = None,
    ) -> int:
        """
        Publica los logros de la partida y devuelve cuantos creo. Con
        `published_at` salen en Actividad con esa fecha y no con la de ahora.
        `finished_by`: quien pulsó «Terminar», que no recibe la alerta de cómo acabó
        (solo el número del icono, ADR-063); el cierre automático no lo tiene.
        """

    @abstractmethod
    async def publish_claimed(
        self, quick_match_id: str, player: UserId, finished_at: datetime | None
    ) -> int:
        """
        Publica para `player`, y solo para él, cómo acabó y sus logros de una partida ya
        terminada cuyo hueco reservado acaba de ocupar (ADR-066): en su sitio (la fecha con
        la que se publicó la partida; `finished_at` si no hay nada publicado) y sin alerta
        al móvil; y reescribe los resultados de los demás, que ya le nombran con su cuenta.
        No falla: devuelve cuántos publicó.
        """

    @abstractmethod
    async def rewrite_results(self, quick_match_id: str) -> int:
        """
        Reescribe en su sitio los resultados ya publicados de una partida terminada (su
        rival o compañero, con cuenta o como invitado): alguien ocupó o liberó un hueco
        reservado (ADR-066). Sin avisos ni fecha nueva. Devuelve cuántos cambió.
        """
