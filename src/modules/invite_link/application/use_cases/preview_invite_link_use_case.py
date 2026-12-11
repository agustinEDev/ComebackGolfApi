"""Caso de Uso: lo que se ve de un enlace sin sesión (ADR-066)."""

from src.modules.invite_link.application.dto.invite_link_dto import (
    InviteLinkPreviewDTO,
    PreviewInviteLinkRequestDTO,
    ReservedSlotPreviewDTO,
)
from src.modules.invite_link.application.exceptions import InviteLinkNotFoundError
from src.modules.invite_link.application.ports.destinos_port import IDestinosDeLosEnlaces
from src.modules.invite_link.application.ports.invite_link_signer_port import IInviteLinkSigner
from src.modules.invite_link.application.use_cases.enlace_del_token import (
    dia_del_destino,
    el_del_token,
    invita_activo,
)
from src.modules.invite_link.domain.repositories.invite_link_unit_of_work_interface import (
    InviteLinkUnitOfWorkInterface,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada


class PreviewInviteLinkUseCase:
    """
    El nombre de quien invita (`display_name`, la regla única del alias) y lo justo del
    destino: nombre, fecha, campo, formato, plazas libres, estado y, de una partida, sus
    huecos reservados sin ocupar, con el token canónico.
    Anulado (también al borrar la cuenta del creador): solo su tipo y `REVOKED`, nada más
    (M1). `CLOSED` y sin nombre si quien invita tiene la cuenta desactivada. Un token manipulado, uno de un enlace que no existe y uno
    cuyo destino ya no está: el mismo 404.
    """

    def __init__(
        self,
        uow: InviteLinkUnitOfWorkInterface,
        destinos: IDestinosDeLosEnlaces,
        firma: IInviteLinkSigner,
        user_uow: UserUnitOfWorkInterface,
    ):
        self._uow = uow
        self._destinos = destinos
        self._firma = firma
        self._user_uow = user_uow

    async def execute(self, request: PreviewInviteLinkRequestDTO) -> InviteLinkPreviewDTO:
        """
        Raises:
            InviteLinkNotFoundError: Token malo, enlace inexistente o destino desaparecido
        """
        link = await el_del_token(self._uow, self._firma, request.token)
        token = self._firma.sign(link.id)
        if not link.is_live:
            # Anulado: ni quién invita ni nada del destino, solo que ya no vale (M1)
            return InviteLinkPreviewDTO(target_kind=link.target_kind, state="REVOKED", token=token)
        quien = UserId(request.viewer_id) if request.viewer_id is not None else None
        ficha = await self._destinos.ficha(link.target_kind, link.target_id, quien)
        if ficha is None:
            raise InviteLinkNotFoundError("Invite link not found")
        async with self._user_uow:
            cuenta = await self._user_uow.users.find_by_id(link.created_by)
        activo = invita_activo(cuenta)
        estado = ficha.state.value if activo else EstadoDeLaEntrada.CLOSED.value
        zona = cuenta.time_zone.zona if cuenta is not None and cuenta.time_zone else None
        return InviteLinkPreviewDTO(
            target_kind=link.target_kind,
            inviter_name=cuenta.display_name if cuenta is not None and activo else None,
            target_name=ficha.name,
            date=dia_del_destino(ficha, zona),
            course_name=ficha.course_name,
            format=ficha.format,
            free_places=ficha.free_places,
            state=estado,
            token=token,
            # En un torneo que ya es público no se aplica (decisión del dueño), ni a quien
            # mira con sesión y ya está invitado: entraría directo
            requires_approval=link.requires_approval
            and ficha.approval_allowed
            and not ficha.viewer_invited,
            # «¿Eres Juan?»: solo si el enlace deja entrar (ADR-066)
            reserved_slots=[
                ReservedSlotPreviewDTO(participant_id=h.participant_id, name=h.name)
                for h in ficha.reserved_slots
            ]
            if activo
            else [],
        )
