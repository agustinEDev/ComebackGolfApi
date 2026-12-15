"""Caso de Uso: lo que se ve de un enlace sin sesión (ADR-066)."""

from src.modules.invite_link.application.dto.invite_link_dto import (
    InviteLinkPreviewDTO,
    PreviewInviteLinkRequestDTO,
)
from src.modules.invite_link.application.exceptions import InviteLinkNotFoundError
from src.modules.invite_link.application.ports.destinos_port import (
    FichaDelDestino,
    IDestinosDeLosEnlaces,
)
from src.modules.invite_link.application.ports.invite_link_signer_port import IInviteLinkSigner
from src.modules.invite_link.application.use_cases.enlace_del_token import (
    dia_del_destino,
    el_del_token,
    invita_activo,
)
from src.modules.invite_link.domain.entities.invite_link import InviteLink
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
    destino: nombre, fecha, campo, formato, plazas libres y estado, con el token canónico.
    El personal de un hueco (ADR-067): su barra, sin plazas, y su estado es el del hueco:
    OPEN si está libre y se puede ocupar, ALREADY_PLAYING si quien mira ya juega, CLOSED si
    no; gastado, solo USED (salvo a quien lo gastó y sigue dentro).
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
        if link.is_used and not _sigue_dentro(link, ficha, quien):
            # Gastado, como anulado: nada de la partida ni de quien invita (ADR-067)
            return InviteLinkPreviewDTO(target_kind=link.target_kind, state="USED", token=token)
        async with self._user_uow:
            cuenta = await self._user_uow.users.find_by_id(link.created_by)
        activo = invita_activo(cuenta)
        estado = ficha.state.value if activo else EstadoDeLaEntrada.CLOSED.value
        zona = cuenta.time_zone.zona if cuenta is not None and cuenta.time_zone else None
        comun: dict[str, object] = {
            "target_kind": link.target_kind,
            "inviter_name": cuenta.display_name if cuenta is not None and activo else None,
            "target_name": ficha.name,
            "date": dia_del_destino(ficha, zona),
            "course_name": ficha.course_name,
            "format": ficha.format,
            "token": token,
        }
        if link.is_personal:
            return InviteLinkPreviewDTO.model_validate(
                {**comun, **_lo_del_hueco(link, ficha, activo, quien)}
            )
        return InviteLinkPreviewDTO.model_validate(
            {
                **comun,
                "free_places": ficha.free_places,
                "state": estado,
                # En un torneo que ya es público no se aplica (decisión del dueño), ni a
                # quien mira con sesión y ya está invitado: entraría directo
                "requires_approval": link.requires_approval
                and ficha.approval_allowed
                and not ficha.viewer_invited,
            }
        )


def _sigue_dentro(link: InviteLink, ficha: FichaDelDestino, quien: UserId | None) -> bool:
    """Si quien mira es quien gastó el enlace y sigue en la partida."""
    return quien is not None and quien == link.used_by and quien in ficha.players


def _lo_del_hueco(
    link: InviteLink, ficha: FichaDelDestino, activo: bool, quien: UserId | None
) -> dict[str, object]:
    """
    El estado y la barra del enlace personal de un hueco (ADR-067), como lo diría entrar:
    CLOSED si quien invita ya no está activo o el hueco ya no se puede ocupar; OPEN para
    quien lo gastó y sigue dentro (entrar le dice que ya está); ALREADY_PLAYING para quien
    ya juega en la partida (también el creador); y si no, OPEN, con la barra del hueco para
    pintarla elegida (null en un hueco de antes sin barra). Sin plazas: es un sitio.
    """
    hueco = ficha.hueco(link.personal_for)
    if not activo or (hueco is None and not link.is_used):
        estado = EstadoDeLaEntrada.CLOSED.value
    elif link.is_used:
        estado = EstadoDeLaEntrada.OPEN.value
    elif quien is not None and quien in ficha.players:
        estado = "ALREADY_PLAYING"
    else:
        estado = EstadoDeLaEntrada.OPEN.value
    barra = hueco if estado == EstadoDeLaEntrada.OPEN.value and not link.is_used else None
    return {
        "state": estado,
        "personal": True,
        "tee_color": barra.tee_color if barra is not None else None,
        "tee_gender": barra.tee_gender if barra is not None else None,
        "tee_editable": barra is not None and barra.tee_editable,
    }
