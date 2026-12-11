"""Caso de Uso: entrar con sesión en un torneo o una partida rápida con su enlace (ADR-066)."""

import logging
from uuid import UUID

from src.modules.invite_link.application.dto.invite_link_dto import (
    JoinByInviteLinkRequestDTO,
    JoinByInviteLinkResponseDTO,
)
from src.modules.invite_link.application.exceptions import (
    InviteLinkNotAvailableError,
    InviteLinkNotFoundError,
    MotivoNoDisponible,
)
from src.modules.invite_link.application.ports.aviso_de_entrada_port import (
    IAvisoDeEntradaPorEnlace,
)
from src.modules.invite_link.application.ports.bloqueos_port import IBloqueosDeLosEnlaces
from src.modules.invite_link.application.ports.destinos_port import (
    DestinoDesaparecidoError,
    DestinoNoDisponibleError,
    EntradaEnElDestino,
    FichaDelDestino,
    HuecoNoDisponibleError,
    IDestinosDeLosEnlaces,
)
from src.modules.invite_link.application.ports.invite_link_signer_port import IInviteLinkSigner
from src.modules.invite_link.application.use_cases.enlace_del_token import (
    el_del_token,
    invita_activo,
)
from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.repositories.invite_link_unit_of_work_interface import (
    InviteLinkUnitOfWorkInterface,
)
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada
from src.shared.domain.value_objects.motivo_del_hueco import MotivoDelHueco

logger = logging.getLogger(__name__)

# Por qué no deja entrar el destino, y por qué no se ocupa un hueco: mapeos explícitos
_POR_ESTADO = {
    EstadoDeLaEntrada.CLOSED: MotivoNoDisponible.CLOSED,
    EstadoDeLaEntrada.FULL: MotivoNoDisponible.FULL,
}
_POR_HUECO = {
    MotivoDelHueco.SLOT_TAKEN: MotivoNoDisponible.SLOT_TAKEN,
    MotivoDelHueco.ALREADY_PLAYING: MotivoNoDisponible.ALREADY_PLAYING,
}


class JoinByInviteLinkUseCase:
    """
    Sin correo verificado: el enlace prueba la invitación. En orden:

    - Token malo, enlace o destino inexistentes: 404 (InviteLinkNotFoundError).
    - Enlace anulado: REVOKED. El creador con su propio enlace: OWN_LINK.
    - Quien invita con la cuenta desactivada, o un bloqueo (en cualquier sentido) con el
      creador o, en una partida, con cualquiera de los que ya juegan: CLOSED, como uno
      cerrado (no se delata).
    - Con la fila del enlace bloqueada para leer (anular y entrar se ordenan; dos entradas
      no se esperan entre sí) el destino decide:
      entra, ya estaba (`already_in`), CLOSED o FULL, o le falta algo del perfil
      (PerfilIncompletoParaEntrarError, que pasa tal cual). La entrada se confirma en
      esa misma transacción (la sesión de la petición), y con ella se suelta la fila.
    - Si ha entrado ahora, se avisa al creador; si el aviso falla, ha entrado igual.

    Con `participant_id` ocupa ese hueco reservado de la partida (ADR-066), con las mismas
    puertas: en un torneo, CLOSED; ocupado, SLOT_TAKEN; si ya juega en ella,
    ALREADY_PLAYING. El aviso dice el hueco (y suena también con la partida terminada).
    """

    def __init__(
        self,
        uow: InviteLinkUnitOfWorkInterface,
        destinos: IDestinosDeLosEnlaces,
        firma: IInviteLinkSigner,
        bloqueos: IBloqueosDeLosEnlaces,
        aviso: IAvisoDeEntradaPorEnlace,
        user_uow: UserUnitOfWorkInterface,
    ):
        self._uow = uow
        self._destinos = destinos
        self._firma = firma
        self._bloqueos = bloqueos
        self._aviso = aviso
        self._user_uow = user_uow

    async def execute(self, request: JoinByInviteLinkRequestDTO) -> JoinByInviteLinkResponseDTO:
        """
        Raises:
            InviteLinkNotFoundError: Token malo, enlace inexistente o destino desaparecido
            InviteLinkNotAvailableError: REVOKED, OWN_LINK, CLOSED, FULL, SLOT_TAKEN o
                ALREADY_PLAYING
            PerfilIncompletoParaEntrarError: Si le falta el género o el hándicap
        """
        user_id = UserId(request.user_id)
        link = await el_del_token(self._uow, self._firma, request.token)
        if not link.is_live:
            raise InviteLinkNotAvailableError(MotivoNoDisponible.REVOKED)
        if link.is_created_by(user_id):
            raise InviteLinkNotAvailableError(MotivoNoDisponible.OWN_LINK)
        ficha = await self._destinos.ficha(link.target_kind, link.target_id)
        if ficha is None:
            raise InviteLinkNotFoundError("Invite link not found")
        async with self._user_uow:
            cuenta = await self._user_uow.users.find_by_id(link.created_by)
        # Un bloqueo con el creador, o en una partida con cualquiera de los que ya juegan (B1)
        jugadores = ficha.players if link.target_kind is InviteTargetKind.QUICK_MATCH else ()
        con_quien = {link.created_by, *jugadores}
        if not invita_activo(cuenta) or await self._bloqueos.hay_bloqueo(user_id, con_quien):
            raise InviteLinkNotAvailableError(MotivoNoDisponible.CLOSED)
        hueco = request.participant_id
        if hueco is not None and link.target_kind is not InviteTargetKind.QUICK_MATCH:
            # Un torneo no tiene huecos reservados
            raise InviteLinkNotAvailableError(MotivoNoDisponible.CLOSED)

        async with self._uow:
            bloqueado = await self._uow.invite_links.find_by_id_for_share(link.id)
            if bloqueado is None or not bloqueado.is_live:
                raise InviteLinkNotAvailableError(MotivoNoDisponible.REVOKED)
            try:
                # Si pide aprobar cada entrada, lo dice la fila bloqueada (la de ahora)
                entrada = await self._entra(bloqueado, user_id, hueco)
            except DestinoNoDisponibleError as e:
                # Lo que no se espera (OPEN no puede llegar), cerrado: nunca un 500
                motivo = _POR_ESTADO.get(e.motivo, MotivoNoDisponible.CLOSED)
                raise InviteLinkNotAvailableError(motivo) from e
            except HuecoNoDisponibleError as e:
                raise InviteLinkNotAvailableError(_POR_HUECO[e.motivo]) from e
            except DestinoDesaparecidoError as e:
                raise InviteLinkNotFoundError("Invite link not found") from e

        logger.info(
            "Invite link %s joined: %s %s by user %s (already in: %s, slot: %s)",
            link.id,
            link.target_kind.value,
            link.target_id,
            user_id.value,
            entrada.already_in,
            hueco,
        )
        # También una solicitud: el organizador recibe que alguien pide entrar (ADR-066);
        # pedirlo otra vez no cambia nada, ni se le vuelve a avisar
        if not entrada.already_in and not entrada.repeated_request:
            await self._despues_de_entrar(link, ficha, user_id, hueco, entrada)
        return JoinByInviteLinkResponseDTO(
            target_kind=link.target_kind,
            target_id=link.target_id,
            already_in=entrada.already_in,
            pending_approval=entrada.pending_approval,
        )

    async def _despues_de_entrar(
        self,
        link: InviteLink,
        ficha: FichaDelDestino,
        user_id: UserId,
        hueco: UUID | None,
        entrada: EntradaEnElDestino,
    ) -> None:
        """
        Con la entrada ya confirmada, lo accesorio (si falla, ha entrado igual): lo suyo en
        Actividad si ocupó el hueco de una terminada, y el aviso al creador.
        """
        # `finished` solo lo da ocupar el hueco de una terminada
        if entrada.finished:
            try:
                await self._destinos.publica_lo_ocupado(link.target_kind, link.target_id, user_id)
            except Exception:
                logger.warning("Could not publish a claimed slot", exc_info=True)
        try:
            await self._aviso.entro(
                link,
                ficha,
                user_id,
                hueco=entrada.slot_name,
                pendiente=entrada.pending_approval,
            )
        except Exception:
            # El aviso es accesorio: ya ha entrado (como Actividad en los torneos, G27)
            logger.warning("Could not notify an invite link join", exc_info=True)

    async def _entra(
        self, link: InviteLink, user_id: UserId, hueco: UUID | None
    ) -> EntradaEnElDestino:
        """
        Entra en una plaza libre (o deja su solicitud, si el enlace pide aprobar cada
        entrada), o en el hueco reservado `hueco` si lo pide.
        """
        if hueco is None:
            return await self._destinos.entrar(
                link.target_kind,
                link.target_id,
                user_id,
                link.id.value,
                requires_approval=link.requires_approval,
            )
        return await self._destinos.reclamar(
            link.target_kind, link.target_id, user_id, link.id.value, hueco
        )
