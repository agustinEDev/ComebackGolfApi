"""
Update User Handicap Use Case - Application Layer

Caso de uso para actualizar el hándicap de un usuario individual.
"""

from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.application.ports.handicap_de_la_rfeg_port import (
    IHandicapEncontradoEnLaRfeg,
)
from src.modules.user.application.services.handicap_de_la_rfeg import avisar_de_la_rfeg
from src.modules.user.application.services.numero_del_handicap import (
    numero_si_cambia_lo_del_handicap,
)
from src.modules.user.domain.errors.handicap_errors import (
    HandicapNotFoundError,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.services.consulta_del_handicap import handicap_federativo
from src.modules.user.domain.services.handicap_service import HandicapService
from src.modules.user.domain.value_objects.user_id import UserId


class UpdateUserHandicapUseCase:
    """
    Caso de uso para actualizar el hándicap de un usuario.

    Este caso de uso es reutilizable en diferentes contextos:
    - Registro inicial de usuario
    - Actualización manual
    - Actualización masiva antes de competiciones
    - Actualización antes de iniciar partidos

    El flujo es:
    1. Buscar el usuario en el repositorio
    2. Consultar el hándicap en el servicio externo
    3. Actualizar el usuario
    4. Persistir los cambios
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
        # Si la RFEG lo da, sus competiciones cerradas se enteran (D4, 16 nov 2026)
        self._al_encontrarlo = al_encontrarlo

    async def execute(
        self,
        user_id: UserId,
        manual_handicap: float | None = None,
        *,
        lo_pide_el: bool = True,
    ) -> UserResponseDTO | None:
        """
        Busca y actualiza el hándicap de un usuario.

        Args:
            user_id: ID del usuario a actualizar
            manual_handicap: Hándicap manual opcional. Se usa si RFEG no devuelve resultado.
            lo_pide_el: Si lo pide el propio jugador (False cuando lo hace un admin por él):
                solo él vuelve a encender el aviso que apagó con «No estoy federado»

        Returns:
            DTO del usuario actualizado o None si el usuario no existe

        Raises:
            HandicapNotFoundError: Si no se encuentra el hándicap en RFEG y no se proporciona manual_handicap
            HandicapServiceUnavailableError: Si el servicio RFEG no está disponible
        """
        # 1. Obtener el usuario
        async with self._uow:
            leido = await self._uow.users.find_by_id(user_id)
        if not leido:
            return None

        # 2. Buscar hándicap usando el servicio, FUERA de la transacción: es una llamada
        # de red, y lo que se lee antes de ella no vale para escribir después
        preguntado = (leido.rfeg_licence, leido.get_full_name())
        respuesta = await handicap_federativo(self._handicap_service, leido)

        async with self._uow:
            # Sobre la fila releída con bloqueo: mientras se preguntaba pudo confirmar su
            # ficha, decir «No estoy federado» o cambiar su nombre
            user = await self._uow.users.find_by_id_for_update(user_id)
            if not user:
                return None
            # Si ya no es por quien se preguntó, la respuesta era de la ficha o del nombre
            # de antes: la RFEG no ha dicho nada de esta cuenta. Ni hándicap ni aviso
            vigente = (user.rfeg_licence, user.get_full_name()) == preguntado

            de_la_rfeg = respuesta.handicap if vigente else None
            pedia_atencion = user.handicap_pide_atencion
            # 3. La RFEG contestó: su aviso de la ficha federativa se enciende o se apaga
            # (ADR-070). Si lo ha pedido él, se enciende aunque lo tuviera apagado. Que le
            # tenga sin hándicap legible NO es «no le tiene»: el aviso no se enciende
            if vigente and respuesta.le_tiene:
                user.federacion_lo_encontro()
            elif vigente:
                user.federacion_no_lo_encontro(a_peticion_suya=lo_pide_el)
            # Si la RFEG no da hándicap, usar el manual si fue proporcionado
            handicap_value = de_la_rfeg if de_la_rfeg is not None else manual_handicap

            # 4. Actualizar el hándicap
            if handicap_value is not None:
                user.update_handicap(handicap_value)

            # 5. Persistir cambios: también el aviso encendido de quien no fue encontrado
            await self._uow.users.save(user)
            await self._buzon.encola(numero_si_cambia_lo_del_handicap(user, pedia_atencion))

            # El context manager (__aexit__) hace commit automático y publica eventos

        # Fuera de la transacción: lanzarlo dentro desharía el aviso recién encendido
        if handicap_value is None:
            if user.rfeg_licence is not None:
                # Se buscó por su licencia: el nombre no tiene nada que ver
                raise HandicapNotFoundError(
                    "La RFEG no da un hándicap para tu ficha federativa. "
                    "Proporciona un hándicap manual."
                )
            raise HandicapNotFoundError(
                f"No se encontró hándicap en RFEG para '{user.get_full_name()}'. "
                f"Verifica que el nombre esté correcto o proporciona un hándicap manual."
            )

        # Solo lo que dio la RFEG: el manual no cuenta como actualizado (D1)
        if de_la_rfeg is not None:
            await avisar_de_la_rfeg(self._al_encontrarlo, user_id, de_la_rfeg)
        return UserResponseDTO.model_validate(user)
