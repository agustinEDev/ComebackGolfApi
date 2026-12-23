"""
RefrescoRfeg - Refresca con la RFEG el hándicap de un jugador antes de usarlo (HM-1a).

Vivía dentro de la generación de partidos. Sale aquí porque el stroke play lo
necesita también al fijar la categoría de cada jugador (BE #251).

Las reglas son las de siempre: solo jugadores de España, como mucho una vez al
día (el mismo límite que el refresco del propio jugador al entrar), y nunca
bloquea lo que se está haciendo: un fallo de red o de guardado se registra y se
sigue con el hándicap que había.

Solo se llama para quien NO tiene hándicap propio en la inscripción: ese lo
puso el organizador y la RFEG no lo cambia. Esa decisión es de quien llama.
"""

import logging

from src.modules.competition.domain.services.refresco_de_handicaps_service import (
    ResultadoRefresco,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.services.consulta_del_handicap import handicap_federativo
from src.modules.user.domain.services.handicap_service import HandicapService
from src.modules.user.domain.value_objects.ficha_federativa import PAIS_DE_LA_FEDERACION
from src.shared.domain.services.instante_utc import ahora_en_utc

logger = logging.getLogger(__name__)


class RefrescoRfeg:
    """Pregunta a la RFEG por el hándicap de un jugador si le toca."""

    def __init__(
        self,
        handicap_service: HandicapService | None,
        user_repository: UserRepositoryInterface,
    ):
        """
        Args:
            handicap_service: El servicio de la RFEG; sin él no se refresca nada
            user_repository: Donde se guarda el hándicap nuevo
        """
        self._handicap_service = handicap_service
        self._user_repo = user_repository

    async def si_toca(self, user: User) -> None:
        """Refresca y guarda el hándicap del jugador, si es de España y no se hizo hoy."""
        if user.handicap_updated_at is not None and (
            user.handicap_updated_at.date() == ahora_en_utc().date()
        ):
            return
        await self.consultar(user)

    async def consultar(self, user: User) -> ResultadoRefresco:
        """
        Pregunta a la RFEG siempre, sin el límite de una vez al día, y dice qué pasó.

        Es la de una actualización de hándicaps de una competición (#251): al
        cerrar las inscripciones cuenta lo que diga la RFEG en ese momento,
        aunque el jugador ya se refrescara hoy al entrar.
        """
        if self._handicap_service is None:
            return ResultadoRefresco.FALLIDO

        country_code_value = user.country_code.value if user.country_code else None
        if country_code_value != PAIS_DE_LA_FEDERACION:
            return ResultadoRefresco.SIN_LICENCIA_ESPANOLA

        try:
            handicap_value = (await handicap_federativo(self._handicap_service, user)).handicap
        except Exception:
            logger.warning(
                "RFEG lookup failed for user %s before using it in a competition",
                user.id,
                exc_info=True,
            )
            return ResultadoRefresco.FALLIDO

        if handicap_value is None:
            return ResultadoRefresco.NO_ENCONTRADO

        try:
            user.update_handicap(handicap_value)
            # La RFEG le tiene: su aviso de la ficha federativa se apaga (ADR-070). Si no
            # le encuentra aquí no se enciende: esta pasada no pisa el perfil con una
            # copia leída antes, y la competición ya da su propio aviso
            user.federacion_lo_encontro()
            await self._user_repo.save(user)
        except Exception:
            logger.error(
                "Failed to persist RFEG handicap for user %s before using it in a competition",
                user.id,
                exc_info=True,
            )
            return ResultadoRefresco.FALLIDO
        return ResultadoRefresco.ACTUALIZADO
