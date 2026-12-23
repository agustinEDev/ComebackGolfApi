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
from src.modules.user.application.services.numero_del_handicap import (
    numero_si_cambia_lo_del_handicap,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.services.consulta_del_handicap import (
    RespuestaFederativa,
    handicap_federativo,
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

        if not user.es_de_la_federacion:
            return self._resultado(user, needs_handicap=True)

        # Por quién se pregunta, apuntado ANTES de preguntar: la respuesta es de esta
        # licencia, este nombre y este país, y mientras llega el jugador puede cambiarlos
        preguntado = self._por_quien(user)
        # Y lo que se sabe de él ahora, también antes: si un guardado falla, la sesión
        # deshace la transacción y la entidad ya no se puede leer
        user_id = user.id
        pendiente = user.rfeg_record_pending
        handicap_guardado = user.handicap.value if user.handicap else None
        sin_cambios = self._resultado(user, needs_handicap=True)

        respuesta = await self._consultar_rfeg(user)
        handicap_value = respuesta.handicap if respuesta is not None else None
        if handicap_value is None:
            actual = None
            # La RFEG contestó. Si no le tiene, se enciende el aviso de su ficha (ADR-070);
            # si le tiene sin hándicap legible, su ficha está bien: se apaga el que hubiera
            if respuesta is not None and (not respuesta.le_tiene or pendiente):
                actual = await self._apunta_el_aviso(user_id, preguntado, respuesta.le_tiene)
            return self._resultado(actual, needs_handicap=True) if actual else sin_cambios

        try:
            guardado, vigente = await self._guarda(user_id, handicap_value, preguntado)
        except Exception:
            logger.error(
                "Failed to persist RFEG handicap for user %s",
                user_id,
                exc_info=True,
            )
            # La entidad ya lleva el valor nuevo, pero no quedó guardado: devolverlo
            # sería afirmar algo que la BD no tiene, y null diría que no hay ninguno
            return RefreshOwnHandicapResponseDTO(
                needs_handicap=True,
                handicap=handicap_guardado,
                rfeg_record_pending=pendiente,
            )

        if guardado is not None and vigente:
            await avisar_de_la_rfeg(self._al_encontrarlo, guardado.id, handicap_value)
        # Si la respuesta era de la ficha o del nombre de antes no se ha guardado nada:
        # hay que pedírselo solo si no tiene ninguno
        falta = guardado is not None and not vigente and guardado.handicap is None
        return self._resultado(guardado, needs_handicap=falta) if guardado else None

    async def _guarda(
        self, user_id: UserId, handicap_value: float, preguntado: tuple[str | None, str, bool]
    ) -> tuple[User | None, bool]:
        """
        Guarda el hándicap de la RFEG sobre la fila releída con bloqueo: mientras se
        preguntaba pudo cambiar (un hándicap a mano), y lo leído antes no vale para decidir
        si el hueco del hándicap cambia (ADR-063) ni para guardar encima. Devuelve la cuenta
        (None si ya no existe) y si se guardó.
        """
        async with self._uow:
            user = await self._uow.users.find_by_id_for_update(user_id)
            if user is None:
                return None, False
            # Mientras se preguntaba pudo confirmar otra ficha, dejar la suya o cambiar su
            # nombre: ese hándicap es de quien se preguntó, y ya no es él. No se guarda
            if self._por_quien(user) != preguntado:
                return user, False
            pedia_atencion = user.handicap_pide_atencion
            user.update_handicap(handicap_value)
            user.federacion_lo_encontro()
            await self._uow.users.save(user)
            await self._buzon.encola(numero_si_cambia_lo_del_handicap(user, pedia_atencion))
        return user, True

    @staticmethod
    def _por_quien(user: User) -> tuple[str | None, str, bool]:
        """Por quién se le pregunta a la RFEG: su licencia, su nombre y si es de España."""
        return (user.rfeg_licence, user.get_full_name(), user.es_de_la_federacion)

    async def _apunta_el_aviso(
        self, user_id: UserId, preguntado: tuple[str | None, str, bool], le_tiene: bool
    ) -> User | None:
        """
        Enciende el aviso de la ficha federativa de quien la RFEG no tiene, o apaga el de
        quien sí tiene (ADR-070), sobre la fila releída con bloqueo. Es un refresco
        automático: si él dijo «No estoy federado», se queda apagado.

        None si la cuenta ya no existe o no se pudo guardar: el refresco sigue igual, con
        lo que se sabía antes (la entidad no se puede leer tras deshacer la transacción).
        """
        try:
            async with self._uow:
                user = await self._uow.users.find_by_id_for_update(user_id)
                if user is None:
                    return None
                # Mientras se preguntaba pudo confirmar su ficha o cambiar su nombre o su
                # país: lo que dijo la RFEG era de la cuenta de antes y ya no vale
                if self._por_quien(user) != preguntado:
                    return user
                pedia_atencion = user.handicap_pide_atencion
                aviso = user.rfeg_notice
                if le_tiene:
                    user.federacion_lo_encontro()
                else:
                    user.federacion_no_lo_encontro(a_peticion_suya=False)
                if user.rfeg_notice != aviso:
                    await self._uow.users.save(user)
                    await self._buzon.encola(numero_si_cambia_lo_del_handicap(user, pedia_atencion))
            return user
        except Exception:
            logger.error("Failed to store the RFEG notice for user %s", user_id, exc_info=True)
            return None

    async def _consultar_rfeg(self, user: User) -> RespuestaFederativa | None:
        """
        Lo que contestó la RFEG, o None si no respondió.

        Que no lo encuentre y que no responda acaban igual para el hándicap —hay
        que pedírselo al jugador—, así que el fallo se registra y se trata como un
        None. Pero solo cuando contesta se sabe que no le tiene.
        """
        try:
            return await handicap_federativo(self._handicap_service, user)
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
            rfeg_record_pending=user.rfeg_record_pending,
        )
