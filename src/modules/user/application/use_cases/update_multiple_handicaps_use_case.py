"""
Update Multiple Handicaps Use Case - Application Layer

Caso de uso para actualizar hándicaps de múltiples usuarios.
Útil para actualizar todos los participantes de una competición.
"""

import logging

from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.application.ports.handicap_de_la_rfeg_port import (
    IHandicapEncontradoEnLaRfeg,
)
from src.modules.user.application.services.handicap_de_la_rfeg import avisar_de_la_rfeg
from src.modules.user.application.services.numero_del_handicap import (
    numero_si_cambia_lo_del_handicap,
)
from src.modules.user.domain.errors.handicap_errors import HandicapServiceError
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.services.consulta_del_handicap import (
    RespuestaFederativa,
    handicap_federativo,
)
from src.modules.user.domain.services.handicap_service import HandicapService
from src.modules.user.domain.value_objects.aviso_push import AvisoPush
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


class UpdateMultipleHandicapsUseCase:
    """
    Caso de uso para actualizar hándicaps de múltiples usuarios.

    Útil para:
    - Actualizar todos los participantes de una competición antes de iniciarla
    - Actualizar jugadores de un partido antes de comenzar
    - Actualizaciones masivas programadas

    El proceso actualiza todos los usuarios en una sola transacción,
    pero si un usuario falla, continúa con los demás.
    """

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        handicap_service: HandicapService,
        al_encontrarlo: IHandicapEncontradoEnLaRfeg | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        """
        Inicializa el caso de uso con sus dependencias.

        Args:
            uow: Unit of Work para gestionar transacciones
            handicap_service: Servicio para buscar hándicaps
        """
        self._uow = uow
        # El hándicap que falta cuenta en el número del icono (ADR-063)
        self._buzon = buzon
        self._handicap_service = handicap_service
        # A quien la RFEG dé, sus competiciones cerradas se enteran (R7, 16 nov 2026)
        self._al_encontrarlo = al_encontrarlo

    async def execute(self, user_ids: list[UserId]) -> dict[str, int]:
        """
        Actualiza los hándicaps de múltiples usuarios.

        Args:
            user_ids: Lista de IDs de usuarios a actualizar

        Returns:
            Diccionario con estadísticas de la operación:
            {
                'total': int,              # Total de usuarios procesados
                'updated': int,            # Usuarios actualizados exitosamente
                'not_found': int,          # Usuarios no encontrados en BD
                'no_handicap_found': int,  # Usuarios encontrados pero sin hándicap en RFEG
                'errors': int              # Errores al buscar hándicap
            }

        Note:
            Se pregunta a la RFEG fuera de la transacción; después todos los cambios
            se persisten en una sola transacción corta.
            Si hay errores individuales, continúa con los demás usuarios.
        """
        stats = {
            "total": len(user_ids),
            "updated": 0,
            "not_found": 0,
            "no_handicap_found": 0,
            "errors": 0,
        }

        # 1. Preguntar a la RFEG por cada uno, SIN transacción abierta ni filas bloqueadas:
        # es una llamada de red por jugador, y lo que se lee antes de ella no vale para
        # escribir después (ADR-070). Se apunta por quién se preguntó
        respuestas: list[tuple[UserId, tuple[str | None, str], RespuestaFederativa]] = []
        for user_id in user_ids:
            async with self._uow:
                user = await self._uow.users.find_by_id(user_id)
            if not user:
                stats["not_found"] += 1
                continue
            preguntado = (user.rfeg_licence, user.get_full_name())
            try:
                respuesta = await handicap_federativo(self._handicap_service, user)
            except HandicapServiceError as e:
                stats["errors"] += 1
                logger.error(
                    "Error actualizando hándicap para el usuario %s: %s",
                    user_id,
                    type(e).__name__,
                )
                continue
            respuestas.append((user_id, preguntado, respuesta))

        # 2. Guardar, en una sola transacción corta y sobre cada fila releída con bloqueo
        encontrados: list[tuple[UserId, float]] = []
        numeros: list[AvisoPush] = []
        async with self._uow:
            for user_id, preguntado, respuesta in respuestas:
                user = await self._uow.users.find_by_id_for_update(user_id)
                if not user:
                    stats["not_found"] += 1
                    continue
                if (user.rfeg_licence, user.get_full_name()) != preguntado:
                    # Mientras se preguntaba confirmó o dejó su ficha, o cambió su nombre:
                    # la respuesta era de la cuenta de antes. No se guarda nada
                    stats["no_handicap_found"] += 1
                    continue

                pedia_atencion = user.handicap_pide_atencion
                if respuesta.le_tiene:
                    user.federacion_lo_encontro()
                else:
                    # Es automático: si dijo «No estoy federado», se queda apagado
                    user.federacion_no_lo_encontro(a_peticion_suya=False)
                if respuesta.handicap is not None:
                    user.update_handicap(respuesta.handicap)
                    stats["updated"] += 1
                    encontrados.append((user_id, respuesta.handicap))
                else:
                    stats["no_handicap_found"] += 1
                    logger.info("No se encontró hándicap en RFEG para el usuario %s", user_id)
                await self._uow.users.save(user)
                numeros.extend(numero_si_cambia_lo_del_handicap(user, pedia_atencion))

            # El número del icono de los que cambian (ADR-063), de una vez y al final, en
            # la misma transacción que sus cambios y tomando las filas en el mismo orden
            await self._buzon.encola(numeros)

        # Ya guardados: solo lo que dio la RFEG
        for user_id, handicap_value in encontrados:
            await avisar_de_la_rfeg(self._al_encontrarlo, user_id, handicap_value)
        return stats
