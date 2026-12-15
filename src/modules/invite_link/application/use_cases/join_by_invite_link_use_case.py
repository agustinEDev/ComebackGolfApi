"""
Caso de Uso: entrar con sesión con un enlace: en un torneo con el de grupo (ADR-066), o en
su hueco de una partida rápida con el personal (ADR-067).
"""

import logging
from uuid import UUID

from src.modules.invite_link.application.dto.invite_link_dto import (
    JoinByInviteLinkRequestDTO,
    JoinByInviteLinkResponseDTO,
)
from src.modules.invite_link.application.exceptions import (
    BarraSoloConElPersonalError,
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
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada
from src.shared.domain.value_objects.motivo_del_hueco import MotivoDelHueco

logger = logging.getLogger(__name__)

# Por qué no deja entrar el destino, y por qué no se ocupa un hueco: mapeos explícitos
_POR_ESTADO = {
    EstadoDeLaEntrada.CLOSED: MotivoNoDisponible.CLOSED,
    EstadoDeLaEntrada.FULL: MotivoNoDisponible.FULL,
}
# Con el personal, su hueco que ya no está libre (quitado, ocupado): CLOSED, como lo dice la
# vista previa; el enlace gastado se mira antes, con su fila bloqueada (ADR-067)
_POR_HUECO = {
    MotivoDelHueco.SLOT_TAKEN: MotivoNoDisponible.CLOSED,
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

    Con el enlace personal de un hueco (ADR-067) ocupa ese hueco, con la barra que elija
    (o la del hueco), y lo gasta: de un solo uso. Ya gastado: quien lo gastó y sigue dentro,
    `already_in`; cualquier otro (o él, si el creador le liberó), ALREADY_USED. Su hueco
    que ya no está libre, CLOSED; si ya juega en ella, ALREADY_PLAYING; una barra que el
    campo no tiene, BarraNoValidaError, mirada antes de bloquear el enlace. El enlace se
    gasta con su fila bloqueada y antes de ocupar: un fallo al ocupar lo deja sin gastar. El aviso dice el hueco (y suena también con
    la partida terminada). Uno de grupo de una partida rápida ya no está vivo: REVOKED.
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
            InviteLinkNotAvailableError: REVOKED, OWN_LINK, CLOSED, FULL, ALREADY_USED o
                ALREADY_PLAYING
            PerfilIncompletoParaEntrarError: Si le falta el género o el hándicap
            BarraNoValidaError: Si la barra elegida no es del campo
            BarraSoloConElPersonalError: Si trae barra con un enlace de grupo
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
        hueco = link.personal_for
        # Leídos ya: entrar en un torneo confirma y, si algo se deshace (una doble pulsación),
        # la fila caduca en la sesión y no se puede volver a leer aquí
        enlace_id, kind, destino = link.id, link.target_kind, link.target_id
        # Gastado: lo dice antes que nada de la barra (se vuelve a mirar con su fila bloqueada)
        if link.is_used:
            return await self._ya_usado(link, ficha, user_id)
        await self._mira_la_barra(link, request)

        async with self._uow:
            repo = self._uow.invite_links
            # El personal, con su fila bloqueada para escribir: dos a la vez, uno lo gasta
            bloqueado = await (
                repo.find_by_id_for_update(link.id)
                if hueco is not None
                else repo.find_by_id_for_share(link.id)
            )
            if bloqueado is None or not bloqueado.is_live:
                raise InviteLinkNotAvailableError(MotivoNoDisponible.REVOKED)
            if bloqueado.is_used:
                return await self._ya_usado(bloqueado, ficha, user_id, releer=True)
            # El de una partida, gastado ANTES de ocupar, y volcado: ocupar confirma la
            # transacción y se lleva las dos cosas; si falla, se deshacen juntas (ADR-067)
            gasta_antes = hueco is not None and link.target_kind is InviteTargetKind.QUICK_MATCH
            if gasta_antes:
                await self._gasta(bloqueado, user_id)
            # Si pide aprobar cada entrada, lo dice la fila bloqueada (la de ahora)
            entrada = await self._entra_o_dice_por_que(bloqueado, user_id, request)
            if hueco is not None and not gasta_antes:
                # El de un torneo, al aceptarla: aceptar confirma a mitad (las reglas de
                # siempre de las invitaciones); la invitación, atada al primero, es la que
                # no deja entrar a otro (ADR-067)
                otra_vez = await repo.find_by_id_for_update(enlace_id)
                await self._gasta(otra_vez or bloqueado, user_id)

        logger.info(
            "Invite link %s joined: %s %s by user %s (already in: %s, slot: %s)",
            enlace_id,
            kind.value,
            destino,
            user_id.value,
            entrada.already_in,
            hueco,
        )
        # También una solicitud: el organizador recibe que alguien pide entrar (ADR-066);
        # pedirlo otra vez no cambia nada, ni se le vuelve a avisar
        if not entrada.already_in and not entrada.repeated_request:
            await self._despues_de_entrar(link, ficha, user_id, hueco, entrada)
        return JoinByInviteLinkResponseDTO(
            target_kind=kind,
            target_id=destino,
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

    async def _entra_o_dice_por_que(
        self, link: InviteLink, user_id: UserId, request: JoinByInviteLinkRequestDTO
    ) -> EntradaEnElDestino:
        """Entra, o el motivo con su código: los errores del destino, a los del enlace."""
        # Leído antes: si entrar falla, su transacción se deshace y la fila caduca en la
        # sesión (leerla después la recargaría fuera de lugar)
        kind = link.target_kind
        try:
            return await self._entra(link, user_id, request)
        except DestinoNoDisponibleError as e:
            # Lo que no se espera (OPEN no puede llegar), cerrado: nunca un 500
            motivo = _POR_ESTADO.get(e.motivo, MotivoNoDisponible.CLOSED)
            raise InviteLinkNotAvailableError(motivo) from e
        except HuecoNoDisponibleError as e:
            raise InviteLinkNotAvailableError(_motivo_del_hueco(kind, e)) from e
        except DestinoDesaparecidoError as e:
            raise InviteLinkNotFoundError("Invite link not found") from e

    async def _gasta(self, link: InviteLink, user_id: UserId) -> None:
        """Lo gasta quien entra (el primero se queda) y lo vuelca."""
        link.mark_used(user_id, ahora_utc_sin_zona())
        await self._uow.invite_links.update(link)

    async def _mira_la_barra(self, link: InviteLink, request: JoinByInviteLinkRequestDTO) -> None:
        """
        La barra elegida, antes de bloquear el enlace: con uno personal, que el campo la
        tiene (ocupar la vuelve a mirar con la partida bloqueada); con uno de grupo, no vale.

        Raises:
            BarraNoValidaError: Si el campo no la tiene
            BarraSoloConElPersonalError: Si el enlace es de grupo
        """
        if request.tee_color is None:
            return
        if link.personal_for is None or link.target_kind is not InviteTargetKind.QUICK_MATCH:
            # En un torneo la barra no se elige al entrar (ADR-067)
            raise BarraSoloConElPersonalError("A tee only goes with a quick match personal link")
        await self._destinos.comprueba_la_barra(
            link.target_kind,
            link.target_id,
            link.personal_for,
            request.tee_color,
            request.tee_gender,
        )

    async def _ya_usado(
        self, link: InviteLink, ficha: FichaDelDestino, user_id: UserId, releer: bool = False
    ) -> JoinByInviteLinkResponseDTO:
        """
        Uno personal ya gastado: quien lo gastó y sigue dentro, ya está; cualquier otro, o
        él si el creador le liberó, ALREADY_USED (ADR-067). Con `releer` (con la fila del
        enlace bloqueada: una doble pulsación lo acaba de gastar), si lo gastó él se relee
        la partida sin confirmar nada: la ficha de antes aún no le tenía dentro.
        """
        # Lo gastó él: ¿sigue dentro? En un torneo, la ficha lo dice solo mirándole a él
        # (su inscripción); con `releer`, una doble pulsación lo acaba de gastar
        torneo = link.target_kind is InviteTargetKind.COMPETITION
        if link.used_by == user_id and (releer or torneo):
            ficha = await self._destinos.ficha(link.target_kind, link.target_id, user_id) or ficha
        if link.used_by != user_id or user_id not in ficha.players:
            raise InviteLinkNotAvailableError(MotivoNoDisponible.ALREADY_USED)
        return JoinByInviteLinkResponseDTO(
            target_kind=link.target_kind, target_id=link.target_id, already_in=True
        )

    async def _entra(
        self, link: InviteLink, user_id: UserId, request: JoinByInviteLinkRequestDTO
    ) -> EntradaEnElDestino:
        """
        Con uno de grupo, entra en una plaza libre (o deja su solicitud, si el enlace pide
        aprobar cada entrada); con uno personal, en su hueco con la barra que elija.
        """
        hueco = link.personal_for
        if hueco is None:
            return await self._destinos.entrar(
                link.target_kind,
                link.target_id,
                user_id,
                link.id.value,
                requires_approval=link.requires_approval,
            )
        return await self._destinos.reclamar(
            link.target_kind,
            link.target_id,
            user_id,
            link.id.value,
            hueco,
            tee_color=request.tee_color,
            tee_gender=request.tee_gender,
        )


def _motivo_del_hueco(kind: InviteTargetKind, error: HuecoNoDisponibleError) -> MotivoNoDisponible:
    """
    Por qué no se ocupa su sitio: en un torneo, una invitación personal ya atada a otro es un
    enlace ya usado; en una partida, su hueco que ya no está libre, CLOSED (ADR-067).
    """
    if kind is InviteTargetKind.COMPETITION and error.motivo is MotivoDelHueco.SLOT_TAKEN:
        return MotivoNoDisponible.ALREADY_USED
    return _POR_HUECO[error.motivo]
