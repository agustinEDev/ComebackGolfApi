"""
Confirm RFEG Record Use Case - Application Layer

El usuario dice cuál de las fichas compatibles de la RFEG es la suya.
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
from src.modules.user.domain.errors.handicap_errors import FichaFederativaNoCompatibleError
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.services.handicap_service import HandicapService
from src.modules.user.domain.services.nombre_federativo import es_compatible
from src.modules.user.domain.value_objects.ficha_federativa import (
    normalizar_licencia,
)
from src.modules.user.domain.value_objects.user_id import UserId


class ConfirmRfegRecordUseCase:
    """
    Guarda la ficha federativa que el usuario confirma, y su hándicap (23 dic 2026).

    Nunca se fía de lo que manda el cliente: vuelve a preguntar a la RFEG y solo
    acepta una licencia que siga entre las fichas compatibles con el nombre de
    la cuenta. El hándicap es el de esa respuesta, no uno que llegue en la
    petición.
    """

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        handicap_service: HandicapService,
        al_encontrarlo: IHandicapEncontradoEnLaRfeg | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._uow = uow
        self._handicap_service = handicap_service
        # Si la RFEG da el hándicap, sus competiciones cerradas se enteran (D4)
        self._al_encontrarlo = al_encontrarlo
        # El hándicap que falta cuenta en el número del icono (ADR-063)
        self._buzon = buzon

    async def execute(self, user_id: UserId, licence: str) -> UserResponseDTO | None:
        """
        Confirma la ficha de esa licencia; None si el usuario ya no existe.

        Raises:
            LicenciaFederativaNoValidaError: Si no tiene forma de licencia
            FichaFederativaNoCompatibleError: Si esa ficha no es compatible con
                el nombre de la cuenta, o la cuenta no es de España
            HandicapServiceUnavailableError: Si la RFEG no responde
        """
        licencia = normalizar_licencia(licence)

        async with self._uow:
            user = await self._uow.users.find_by_id(user_id)
        if user is None:
            return None

        if not user.es_de_la_federacion:
            raise FichaFederativaNoCompatibleError(
                "Only accounts from Spain can confirm a federation record"
            )

        # Por la licencia, no repasando las candidatas: el buscador devuelve pocas, y con
        # un nombre muy común la suya podría no estar entre ellas. La regla es la misma
        # que al listarlas: la ficha tiene que ser compatible con el nombre de la cuenta
        ficha = await self._handicap_service.buscar_por_licencia(licencia)
        if ficha is None or not es_compatible(user.get_full_name(), ficha.nombre):
            raise FichaFederativaNoCompatibleError(
                "That federation record does not match the name of the account"
            )

        # Sobre la fila releída con bloqueo: mientras se preguntaba pudo cambiar
        # (un hándicap a mano), y lo leído antes no vale para decidir si el hueco
        # del hándicap cambia (ADR-063) ni para guardar encima
        async with self._uow:
            user = await self._uow.users.find_by_id_for_update(user_id)
            if user is None:
                return None
            # Y la regla, otra vez sobre esta fila: mientras la RFEG contestaba pudo
            # cambiar su nombre o su país, y la ficha ya no sería compatible
            if not user.es_de_la_federacion or not es_compatible(
                user.get_full_name(), ficha.nombre
            ):
                raise FichaFederativaNoCompatibleError(
                    "That federation record does not match the name of the account"
                )
            pedia_atencion = user.handicap_pide_atencion
            # Confirmar apaga el aviso de la ficha; con hándicap legible, cierra también su hueco
            user.confirma_ficha_federativa(ficha.licencia)
            if ficha.handicap is not None:
                user.update_handicap(ficha.handicap)
            await self._uow.users.save(user)
            await self._buzon.encola(numero_si_cambia_lo_del_handicap(user, pedia_atencion))

        if ficha.handicap is not None:
            await avisar_de_la_rfeg(self._al_encontrarlo, user_id, ficha.handicap)
        return UserResponseDTO.model_validate(user)
