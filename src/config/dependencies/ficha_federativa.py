"""
Proveedores de la ficha federativa del usuario: las fichas de la RFEG que pueden ser
la suya, confirmar una y desvincularla (23 dic 2026). Fuera de `usuarios`, que está en
el tope de líneas; solo usan piezas de `comun`.
"""

from fastapi import Depends

from src.config.dependencies.comun import (
    get_aviso_de_la_rfeg,
    get_buzon_de_avisos,
    get_handicap_service,
    get_uow,
)
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos
from src.modules.user.application.ports.handicap_de_la_rfeg_port import (
    IHandicapEncontradoEnLaRfeg,
)
from src.modules.user.application.use_cases.confirm_rfeg_record_use_case import (
    ConfirmRfegRecordUseCase,
)
from src.modules.user.application.use_cases.declare_not_federated_use_case import (
    DeclareNotFederatedUseCase,
)
from src.modules.user.application.use_cases.list_rfeg_candidates_use_case import (
    ListRfegCandidatesUseCase,
)
from src.modules.user.application.use_cases.unlink_rfeg_record_use_case import (
    UnlinkRfegRecordUseCase,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.services.handicap_service import HandicapService


def get_list_rfeg_candidates_use_case(
    uow: UserUnitOfWorkInterface = Depends(get_uow),
    handicap_service: HandicapService = Depends(get_handicap_service),
) -> ListRfegCandidatesUseCase:
    """Proveedor de ListRfegCandidatesUseCase: las fichas de la RFEG que pueden ser suyas."""
    return ListRfegCandidatesUseCase(uow, handicap_service)


def get_confirm_rfeg_record_use_case(
    uow: UserUnitOfWorkInterface = Depends(get_uow),
    handicap_service: HandicapService = Depends(get_handicap_service),
    al_encontrarlo: IHandicapEncontradoEnLaRfeg | None = Depends(get_aviso_de_la_rfeg),
    buzon: IBuzonDeAvisos = Depends(get_buzon_de_avisos),
) -> ConfirmRfegRecordUseCase:
    """Proveedor de ConfirmRfegRecordUseCase: el usuario confirma su ficha de la RFEG."""
    # Si la RFEG da el hándicap, sus competiciones cerradas se enteran (D4)
    return ConfirmRfegRecordUseCase(uow, handicap_service, al_encontrarlo, buzon)


def get_unlink_rfeg_record_use_case(
    uow: UserUnitOfWorkInterface = Depends(get_uow),
) -> UnlinkRfegRecordUseCase:
    """Proveedor de UnlinkRfegRecordUseCase: «No soy yo»."""
    return UnlinkRfegRecordUseCase(uow)


def get_declare_not_federated_use_case(
    uow: UserUnitOfWorkInterface = Depends(get_uow),
    buzon: IBuzonDeAvisos = Depends(get_buzon_de_avisos),
) -> DeclareNotFederatedUseCase:
    """Proveedor de DeclareNotFederatedUseCase: «No estoy federado» apaga el aviso."""
    return DeclareNotFederatedUseCase(uow, buzon)
