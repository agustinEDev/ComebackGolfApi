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
from src.modules.user.domain.services.consulta_del_handicap import handicap_federativo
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
            Todos los cambios se persisten en una sola transacción.
            Si hay errores individuales, continúa con los demás usuarios.
        """
        stats = {
            "total": len(user_ids),
            "updated": 0,
            "not_found": 0,
            "no_handicap_found": 0,
            "errors": 0,
        }

        encontrados: list[tuple[UserId, float]] = []
        numeros: list[AvisoPush] = []
        async with self._uow:
            for user_id in user_ids:
                # 1. Buscar usuario
                user = await self._uow.users.find_by_id(user_id)
                if not user:
                    stats["not_found"] += 1
                    continue

                # 2. Intentar actualizar hándicap
                try:
                    respuesta = await handicap_federativo(self._handicap_service, user)
                    handicap_value = respuesta.handicap

                    pedia_atencion = user.handicap_pide_atencion
                    if handicap_value is not None:
                        user.update_handicap(handicap_value)
                        user.federacion_lo_encontro()
                        await self._uow.users.save(user)
                        numeros.extend(numero_si_cambia_lo_del_handicap(user, pedia_atencion))
                        stats["updated"] += 1
                        encontrados.append((user_id, handicap_value))
                    else:
                        # Hándicap no encontrado en RFEG (respuesta válida). Si no le
                        # tiene, se le enciende el aviso de la ficha federativa (ADR-070);
                        # si le tiene sin hándicap legible, su ficha está bien y no
                        if not respuesta.le_tiene:
                            user.federacion_no_lo_encontro(a_peticion_suya=False)
                            await self._uow.users.save(user)
                            numeros.extend(numero_si_cambia_lo_del_handicap(user, pedia_atencion))
                        stats["no_handicap_found"] += 1
                        logger.info(
                            "No se encontró hándicap en RFEG para el usuario %s",
                            user.id,
                        )

                except HandicapServiceError as e:
                    stats["errors"] += 1
                    logger.error(
                        "Error actualizando hándicap para el usuario %s: %s",
                        user.id,
                        type(e).__name__,
                    )

            # El número del icono de los que ganaron o perdieron el hándicap (ADR-063), de
            # una vez y al final: en la misma transacción que sus cambios, pero sin tener
            # filas de la cola bloqueadas mientras se pregunta a la RFEG (una llamada de
            # red por jugador), y tomándolas siempre en el mismo orden
            await self._buzon.encola(numeros)

            # El context manager (__aexit__) hace commit automático al final (transacción única)

        # Ya guardados: solo lo que dio la RFEG
        for user_id, handicap_value in encontrados:
            await avisar_de_la_rfeg(self._al_encontrarlo, user_id, handicap_value)
        return stats
