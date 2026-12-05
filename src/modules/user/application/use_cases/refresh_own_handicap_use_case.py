"""
Refresh Own Handicap Use Case - Application Layer

Refresca desde la RFEG el hándicap del usuario autenticado (BE #340).
"""

import logging

from src.modules.user.application.dto.user_dto import (
    RefreshOwnHandicapRequestDTO,
    RefreshOwnHandicapResponseDTO,
)
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.application.ports.handicap_de_la_rfeg_port import (
    IHandicapEncontradoEnLaRfeg,
)
from src.modules.user.application.services.handicap_de_la_rfeg import avisar_de_la_rfeg
from src.modules.user.application.services.numero_del_handicap import numero_si_cambia_el_hueco
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.services.handicap_service import HandicapService
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_en_utc

logger = logging.getLogger(__name__)


class RefreshOwnHandicapUseCase:
    """
    Refresca el hándicap del propio usuario, una vez al día y solo en España.

    Vivía dentro del login (HM-2a), y el login esperaba a la RFEG antes de
    contestar: hasta 20 s cuando la federación iba lenta, y el 21 sep 2026 tardó
    un minuto. Ahora el frontend lo pide aparte, después de entrar, y el login
    contesta al momento. Las reglas son las mismas.

    La consulta a la RFEG se hace FUERA de la unidad de trabajo: puede tardar el
    timeout entero, y mientras tanto no tiene sentido tener una conexión a la BD
    ocupada para nada.
    """

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        handicap_service: HandicapService,
        al_encontrarlo: IHandicapEncontradoEnLaRfeg | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        """
        Args:
            uow: Unit of Work para leer y guardar el usuario
            handicap_service: Servicio de hándicap de la RFEG
        """
        self._uow = uow
        # El hándicap que falta cuenta en el número del icono (ADR-063)
        self._buzon = buzon
        self._handicap_service = handicap_service
        # Si la RFEG lo da, sus competiciones cerradas se enteran (D4, 16 nov 2026)
        self._al_encontrarlo = al_encontrarlo

    async def execute(
        self, request: RefreshOwnHandicapRequestDTO
    ) -> RefreshOwnHandicapResponseDTO | None:
        """
        Refresca el hándicap y dice si hay que pedírselo al jugador.

        Args:
            request: El id del usuario autenticado

        Returns:
            El resultado, o None si el usuario ya no existe
        """
        async with self._uow:
            user = await self._uow.users.find_by_id(UserId(request.user_id))
        if user is None:
            return None

        # UTC-aware: handicap_updated_at se guarda en UTC y la comparación de
        # fechas tiene que hacerse en el mismo huso
        ahora = ahora_en_utc()
        actualizado_hoy = (
            user.handicap_updated_at is not None and user.handicap_updated_at.date() == ahora.date()
        )
        if actualizado_hoy:
            return self._resultado(user, needs_handicap=False)

        pais = user.country_code.value if user.country_code else None
        if pais != "ES":
            return self._resultado(user, needs_handicap=True)

        handicap_value = await self._consultar_rfeg(user)
        if handicap_value is None:
            return self._resultado(user, needs_handicap=True)

        # Lo que hay guardado ahora: si el guardado falla, es lo que sigue siendo cierto
        handicap_guardado = user.handicap.value if user.handicap else None
        try:
            guardado = await self._guarda(user.id, handicap_value)
        except Exception:
            logger.error(
                "Failed to persist RFEG handicap for user %s",
                user.id,
                exc_info=True,
            )
            # La entidad ya lleva el valor nuevo, pero no quedó guardado: devolverlo
            # sería afirmar algo que la BD no tiene, y null diría que no hay ninguno
            return RefreshOwnHandicapResponseDTO(needs_handicap=True, handicap=handicap_guardado)

        if guardado is not None:
            await avisar_de_la_rfeg(self._al_encontrarlo, guardado.id, handicap_value)
        return self._resultado(guardado, needs_handicap=False) if guardado else None

    async def _guarda(self, user_id: UserId, handicap_value: float) -> User | None:
        """
        Guarda el hándicap de la RFEG sobre la fila releída con bloqueo: mientras se
        preguntaba pudo cambiar (un hándicap a mano), y lo leído antes no vale para decidir
        si el hueco del hándicap cambia (ADR-063) ni para guardar encima. None si la cuenta
        ya no existe.
        """
        async with self._uow:
            user = await self._uow.users.find_by_id_for_update(user_id)
            if user is None:
                return None
            tenia_handicap = user.handicap is not None
            user.update_handicap(handicap_value)
            await self._uow.users.save(user)
            await self._buzon.encola(numero_si_cambia_el_hueco(user, tenia_handicap))
        return user

    async def _consultar_rfeg(self, user: User) -> float | None:
        """
        El hándicap según la RFEG, o None si no lo da.

        Que no lo encuentre y que no responda acaban igual —hay que pedírselo al
        jugador—, así que el fallo se registra y se trata como un None.
        """
        try:
            return await self._handicap_service.search_handicap(user.get_full_name())
        except Exception:
            logger.warning(
                "RFEG lookup failed for user %s during handicap refresh",
                user.id,
                exc_info=True,
            )
            return None

    @staticmethod
    def _resultado(user: User, *, needs_handicap: bool) -> RefreshOwnHandicapResponseDTO:
        return RefreshOwnHandicapResponseDTO(
            needs_handicap=needs_handicap,
            handicap=user.handicap.value if user.handicap else None,
        )
