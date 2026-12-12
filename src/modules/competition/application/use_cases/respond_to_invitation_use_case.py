"""Caso de Uso: Responder a una Invitacion (ACCEPT/DECLINE)."""

from uuid import UUID

from src.modules.competition.application.dto.invitation_dto import (
    RespondInvitationRequestDTO,
    RespondInvitationResponseDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    InvitationNotFoundError,
    NotInviteeError,
)
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.correo_del_invitado import (
    correo_del_invitado,
)
from src.modules.competition.application.services.cupo_de_la_competicion import al_entrar_uno
from src.modules.competition.application.services.entrada_aprobada import (
    exigir_que_puede_entrar,
    hacer_sitio,
    inscribir_aprobado,
)
from src.modules.competition.application.services.inscripcion_que_vuelve import viva
from src.modules.competition.application.services.invitaciones_al_cerrar import (
    AlLlenarse,
    avisar_al_llenarse,
)
from src.modules.competition.application.services.nombre_de_quien_invita import (
    nombre_de_quien_invita,
    quieren_su_nombre_legal,
)
from src.modules.competition.application.services.numero_de_los_invitados import (
    las_que_contaban,
    numeros_de_los_invitados,
)
from src.modules.competition.application.services.numero_del_icono import los_que_organizan
from src.modules.competition.application.services.plazo_de_inscripcion import (
    PlazoDeInscripcion,
)
from src.modules.competition.application.services.quien_ve_la_privada import posterior
from src.modules.competition.application.services.retirar_la_invitacion import (
    avisar_de_las_retiradas,
    encolar_sus_numeros,
    retirar_la_invitacion,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.exceptions.competition_violations import (
    InvalidInvitationStatusViolation,
    InvitationNoRoomViolation,
    InvitationOnHoldViolation,
    InvitationSupersededViolation,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.services.competition_policy import INSCRIPCION_CERRADA
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.application.services.cuenta_activa import bloquea_la_cuenta_activa
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class RespondToInvitationUseCase:
    """Permite al invitado aceptar o rechazar una invitacion."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        actividad: CompetitionActivityPublisherInterface | None = None,
        plazo: PlazoDeInscripcion | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._uow = uow
        self._user_uow = user_uow
        # El número del icono del invitado (por su cuenta y por su correo verificado),
        # en la misma transacción que la invitación (ADR-063)
        self._buzon = buzon
        # Pasado el plazo de inscripción no se acepta (C2, 15 nov 2026); sin él, no se mira
        self._plazo = plazo
        # Los avisos de Actividad (BE-2); sin el, no se avisa
        self._actividad = AvisosDeActividad(actividad)

    async def execute(self, request: RespondInvitationRequestDTO) -> RespondInvitationResponseDTO:
        """Acepta o rechaza; una invitación a un correo sin verificar es como inexistente (F-07)."""
        invitation_id = InvitationId(request.invitation_id)
        current_user_id = UserId(request.user_id)
        action = request.action.upper()

        if action not in ("ACCEPT", "DECLINE"):
            raise ValueError(f"Invalid action: {action}. Must be ACCEPT or DECLINE.")

        # Obtener email del usuario actual
        async with self._user_uow:
            current_user = await self._user_uow.users.find_by_id(current_user_id)
            if not current_user:
                raise NotInviteeError("Authenticated user not found. Cannot respond to invitation.")
            # Su correo casa invitaciones solo si esta verificado (F-07)
            current_user_email = correo_del_invitado(
                str(current_user.email), current_user.email_verified
            )

        # Fase 0: una de antes de que le quitaran o rechazaran no le readmite (ADR-066)
        await self._retirar_si_superada(invitation_id, action, current_user_id, current_user_email)

        # Fase 1: Verificar expiracion y persistir si cambio
        non_pending_status, sin_plaza = await self._cerrar_si_toca(
            invitation_id, action, current_user_id, current_user_email
        )

        if sin_plaza:
            raise InvitationNoRoomViolation()
        # Una ya sin plaza lo dice en su idioma, no con el estado en crudo
        if non_pending_status == InvitationStatus.NO_ROOM.value:
            raise InvitationNoRoomViolation()
        # Si la invitacion no estaba pending, el commit ya ocurrio; ahora lanzamos
        if non_pending_status:
            raise InvalidInvitationStatusViolation(
                f"Invitation is in status {non_pending_status}. "
                "Only PENDING invitations can be responded to."
            )

        # Fase 2: Procesar la respuesta
        enrollment_id = None
        competition_name = None
        inscrito: tuple[Competition, Enrollment] | None = None
        sin_plaza_ya = AlLlenarse()
        # Si al entrar se deshicieron los equipos formados (B3)
        deshechos = False

        async with self._uow:
            await self._bloquea_su_cuenta_si_acepta(action, current_user_id)
            # Re-fetch para tener la entidad en la sesion actual
            invitation = await self._releer_pendiente(invitation_id, action)

            # Verificar current_user es invitee
            if not self._es_el_invitado(invitation, current_user_id, current_user_email):
                raise NotInviteeError("You are not the invitee of this invitation.")

            # Se decide con la invitacion releida con su fila bloqueada, y antes la
            # competicion: el mismo orden que retirar. Sin bloqueo, aceptar y
            # retirar a la vez leian las dos PENDING, y quedaba un inscrito con la
            # invitacion retirada; o rechazar pisaba una retirada (CodeRabbit, #488)
            if action == "ACCEPT":
                await self._uow.competitions.find_by_id_for_update(invitation.competition_id)
            invitation = await self._releer_pendiente(invitation_id, action, bloqueada=True)

            # Si tenía cuenta al invitarle (y por tanto aviso en Actividad), antes de que
            # responder la ate a quien responde
            tenia_aviso = invitation.invitee_user_id is not None
            # Y si contaba en su número: una en espera (que se puede rechazar) no contaba
            contaba = invitation.is_pending()

            # Ejecutar accion
            if action == "ACCEPT":
                competition, enrollment, sin_plaza_ya, deshechos = await self._handle_accept(
                    invitation, current_user_id
                )
                inscrito = (competition, enrollment)
                enrollment_id, competition_name = enrollment.id.value, str(competition.name)
            else:
                await self._handle_decline(invitation, current_user_id)
            await self._numero_al_responder(invitation, sin_plaza_ya, inscrito, contaba, deshechos)

        # Ya respondida, su aviso de invitado no pide nada: se retira (tabla
        # del 22 oct 2026, C). Luego, si entro, lo de inscrito
        if tenia_aviso:
            await self._actividad.invitation_answered(invitation)
        await self._avisar_si_entro(inscrito)
        # Si ocupo la ultima plaza, las demas pendientes se cerraron solas
        if inscrito is not None:
            await avisar_al_llenarse(self._actividad, inscrito[0], sin_plaza_ya)
        # Y si al entrar se deshicieron los equipos, el organizador lo sabe (B3)
        if deshechos and inscrito is not None:
            await self._actividad.teams_undone_by_entry(*inscrito)

        # Construir respuesta enriquecida
        return await self._build_response(invitation, enrollment_id, competition_name)

    async def _cerrar_si_toca(
        self,
        invitation_id: InvitationId,
        action: str,
        current_user_id: UserId,
        current_user_email: str | None,
    ) -> tuple[str | None, bool]:
        """
        La fase 1: si ya no esta viva (o caduco) se guarda tal cual. Una pendiente
        que se colo en una cerrada pasa a esperar, y en juego se queda sin plaza.
        Devuelve el estado no vivo y si se quedo sin plaza ahora. Una en espera
        sigue a la fase 2: rechazarla se puede; aceptarla, no (P1).

        La que se cierra sola aqui se guarda y retira su aviso de invitado
        aunque la respuesta acabe en error (Agustin, 22 oct 2026).
        """
        non_pending_status = None
        sin_plaza = False
        # La que se cierra sola aqui (caducada o sin plaza): se guarda, y su
        # aviso de invitado se retira aunque la respuesta acabe en error
        cerrada_ahora: Invitation | None = None
        async with self._uow:
            invitation = await self._uow.invitations.find_by_id(invitation_id)
            if not invitation or not self._es_el_invitado(
                invitation, current_user_id, current_user_email
            ):
                # La de otro no existe para él (auditoría de la fase 6, B-16), tampoco la de
                # un correo que aún no ha verificado (F-07: sin verificar, su correo no
                # cuenta): el mismo 404, antes de tocarla y sin decir su estado
                raise InvitationNotFoundError(f"Invitation not found: {invitation_id.value}")

            estado: CompetitionStatus | None = None
            if action == "ACCEPT":
                # Se decide con la competición bloqueada y la invitación releída con la
                # suya, en el orden de cerrar y reabrir: sin esto, reabrir a la vez
                # dejaba una en espera en una abierta (revisión, 15 nov 2026)
                competicion = await self._uow.competitions.find_by_id_for_update(
                    invitation.competition_id
                )
                estado = competicion.status if competicion is not None else None
            # Al rechazar también se decide con su fila bloqueada: leída sin bloqueo, una
            # EXPIRED de antes pisaba la ON_HOLD que el cierre guardaba a la vez (#867)
            invitation = await self._uow.invitations.find_by_id_for_update(invitation_id)
            if invitation is None:
                raise InvitationNotFoundError(f"Invitation not found: {invitation_id.value}")

            estaba_viva = invitation.is_open()
            invitation.check_expiration()

            if not invitation.is_open():
                # Persistir el cambio de estado (ej: PENDING -> EXPIRED)
                await self._uow.invitations.update(invitation)
                non_pending_status = invitation.status.value
                if estaba_viva:
                    cerrada_ahora = invitation
            elif (
                action == "ACCEPT"
                and invitation.is_pending()
                # Ya es el invitado (lo de arriba): con el id de otra no se llega aquí
                and estado in INSCRIPCION_CERRADA
            ):
                # Una pendiente que se coló en una cerrada: espera, como las que
                # cerró el cierre (P1), y la fase 2 lo dice; en juego, sin plaza.
                # Guardado, y no se entra
                if estado is CompetitionStatus.CLOSED:
                    invitation.put_on_hold()
                else:
                    invitation.reject_for_no_room()
                    sin_plaza = True
                await self._uow.invitations.update(invitation)
                cerrada_ahora = invitation

            # La que se cierra aquí deja de contarle: su número, en esta transacción
            if cerrada_ahora is not None:
                await self._buzon.encola(
                    await numeros_de_los_invitados(
                        las_que_contaban([cerrada_ahora]), self._user_uow.users
                    )
                )

        # Ya guardada: fuera su aviso de invitado (Agustin, 22 oct 2026)
        if cerrada_ahora is not None:
            await self._actividad.invitations_closed([cerrada_ahora])
        return non_pending_status, sin_plaza

    async def _retirar_si_superada(
        self, invitation_id: InvitationId, action: str, user_id: UserId, email: str | None
    ) -> None:
        """
        Al aceptar, una invitación suya de antes de que el organizador le quitara o rechazara
        (`removed_at`) se retira, como la retira quien invita (si ya venció, queda EXPIRED),
        y se dice con su código (ADR-066). Con la competición y la invitación bloqueadas, en
        el orden de siempre. La de otro sigue su camino (el 404 de la fase 1).

        Raises:
            InvitationSupersededViolation: Si lo era y estaba viva (ya guardada la retirada)
        """
        if action != "ACCEPT":
            return
        async with self._uow:
            leida = await self._uow.invitations.find_by_id(invitation_id)
            if leida is None or not self._es_el_invitado(leida, user_id, email):
                return
            await self._uow.competitions.find_by_id_for_update(leida.competition_id)
            invitation = await self._uow.invitations.find_by_id_for_update(invitation_id)
            if invitation is None or not invitation.is_open():
                return
            suya = await self._uow.enrollments.find_by_user_and_competition(
                user_id, invitation.competition_id
            )
            if suya is None or posterior(invitation.created_at, suya.removed_at):
                return
            superada = await retirar_la_invitacion(self._uow, invitation)
            await encolar_sus_numeros(self._buzon, self._user_uow.users, [superada])
        await avisar_de_las_retiradas(self._actividad, [superada])
        # Si ya había vencido queda EXPIRED, y la fase 1 lo dice como caducada
        if superada.retirada:
            raise InvitationSupersededViolation()

    async def _avisar_si_entro(self, inscrito: tuple[Competition, Enrollment] | None) -> None:
        """
        Ya guardada, a Actividad: entrar por invitación no es una solicitud
        aceptada; sus amigos lo ven si el torneo es público (BE-2).
        """
        if inscrito is not None:
            await self._actividad.enrolled(*inscrito, accepted_request=False)

    async def _numero_al_responder(
        self,
        invitation: Invitation,
        sin_plaza: AlLlenarse,
        inscrito: tuple[Competition, Enrollment] | None,
        contaba: bool,
        deshechos: bool,
    ) -> None:
        """
        Dentro de la transacción: si contaba, ya no le cuenta (por su cuenta y por su correo
        verificado), ni a los de las pendientes que se cerraron al llenarse; si entró, el
        organizador (un inscrito más, una solicitud suya aprobada sola) y, si al entrar se
        deshicieron los equipos, los capitanes (sus sobres). Una vez (ADR-063).
        """
        invitaciones = [
            *([invitation] if contaba else []),
            *las_que_contaban(sin_plaza.cerradas, sin_plaza.esperaban),
        ]
        organizador: set[UserId] = set()
        if inscrito is not None:
            organizador = los_que_organizan(inscrito[0]) if deshechos else {inscrito[0].creator_id}
        await self._buzon.encola(
            await numeros_de_los_invitados(invitaciones, self._user_uow.users, organizador)
        )

    async def _bloquea_su_cuenta_si_acepta(self, action: str, user_id: UserId) -> None:
        """
        Al aceptar, su cuenta (activa) se bloquea lo primero, antes que la competición y
        la invitación: el borrado la bloquea y luego borra sus invitaciones; al revés se
        esperarían en cruz (ADR-059). Rechazar no guarda nada suyo: no hace falta.
        """
        if action == "ACCEPT":
            await bloquea_la_cuenta_activa(self._user_uow.users, user_id)

    async def _releer_pendiente(
        self, invitation_id: InvitationId, action: str, bloqueada: bool = False
    ) -> Invitation:
        """La invitacion de la fase 2, que tiene que seguir pendiente (o en espera, para
        rechazarla).

        El cierre pudo llegar entre las dos fases y dejarla en espera o sin plaza:
        se dice con su codigo, no con el generico (revision local de la BE #385).
        Con `bloqueada`, releida con su fila bloqueada: es la lectura con la que
        se decide (BE #359).
        """
        repo = self._uow.invitations
        invitation = await (
            repo.find_by_id_for_update(invitation_id)
            if bloqueada
            else repo.find_by_id(invitation_id)
        )
        if invitation and invitation.status == InvitationStatus.NO_ROOM:
            raise InvitationNoRoomViolation()
        if invitation and invitation.is_on_hold():
            if action == "ACCEPT":
                raise InvitationOnHoldViolation()
            return invitation
        if not invitation or not invitation.is_pending():
            raise InvalidInvitationStatusViolation("Invitation is no longer pending.")
        return invitation

    @staticmethod
    def _es_el_invitado(invitation: Invitation, user_id: UserId, email: str | None) -> bool:
        """Si quien responde es el invitado, por su cuenta o por su email verificado."""
        return invitation.is_for_user(user_id) or (
            email is not None and invitation.is_for_email(email)
        )

    async def _handle_accept(
        self, invitation: Invitation, current_user_id: UserId
    ) -> tuple[Competition, Enrollment, AlLlenarse, bool]:
        """
        Procesa la aceptacion de una invitacion. Retorna la competicion, la
        inscripcion, las demas pendientes que se quedaron sin plaza y si se
        deshicieron los equipos formados (B3).
        """
        # Con la fila bloqueada: si se cierra a la vez, uno espera al otro y aquí
        # se lee el estado de verdad, no un «abierta» de antes del cierre (#710)
        competition = await self._uow.competitions.find_by_id_for_update(invitation.competition_id)
        if not competition:
            raise CompetitionNotFoundError(f"Competition not found: {invitation.competition_id}")

        # Abierta y en plazo (C2; rechazar sí se puede), con género (#710) y, en un
        # Stableford o un Medal, con hándicap (#251). Si falta algo, la invitación se
        # queda pendiente para cuando lo rellene. Las mismas reglas que el enlace (ADR-066)
        await exigir_que_puede_entrar(
            self._user_uow.users, self._plazo, competition, current_user_id
        )

        existing_enrollment = await self._uow.enrollments.find_by_user_and_competition(
            current_user_id, invitation.competition_id
        )
        # Una cerrada (rechazada, cancelada, retirada) no impide entrar: se
        # reutiliza (release social 2)
        # Con su propia solicitud pendiente: queria entrar y le invitan, aceptar
        # la aprueba (decidido el 27 oct 2026)
        solicitud = (
            existing_enrollment
            if existing_enrollment is not None
            and existing_enrollment.status == EnrollmentStatus.REQUESTED
            else None
        )
        if viva(existing_enrollment) and solicitud is None:
            raise InvalidInvitationStatusViolation(
                "User already has an enrollment in this competition."
            )

        # Con franjas, el cupo es de sus plazas (28 oct 2026). Con la sala de draft
        # abierta no entra: la invitacion sigue pendiente. Con los equipos formados y
        # sin partidos entra y se deshacen; con partidos, no (B3, 15 nov 2026)
        approved_count, deshechos = await hacer_sitio(self._uow, competition)

        invitation.accept(respondida_por=current_user_id)

        # Aceptar la invitación del organizador le readmite, si él le había quitado (ADR-066)
        enrollment = await inscribir_aprobado(
            self._uow, competition, current_user_id, existing_enrollment, solicitud, readmite=True
        )
        await self._uow.invitations.update(invitation)

        cerradas = await al_entrar_uno(self._uow, competition, approved_count)

        return competition, enrollment, cerradas, deshechos

    async def _handle_decline(self, invitation: Invitation, current_user_id: UserId) -> None:
        """Procesa el rechazo de una invitacion."""
        invitation.decline(respondida_por=current_user_id)
        await self._uow.invitations.update(invitation)

    async def _build_response(
        self,
        invitation: Invitation,
        enrollment_id: UUID | None,
        competition_name: str | None = None,
    ) -> RespondInvitationResponseDTO:
        """Construye el DTO de respuesta enriquecido con nombres."""
        # El mismo nombre que la lista sobre la que se pinta: con uno distinto,
        # aceptar una invitación cambiaba el nombre en la pantalla (BE #239,
        # #710). El que usa quien invita en ESA competición
        async with self._uow:
            legal = bool(
                await quieren_su_nombre_legal(
                    self._uow, [(invitation.competition_id, invitation.inviter_id)]
                )
            )
        async with self._user_uow:
            inviter_user = await self._user_uow.users.find_by_id(invitation.inviter_id)
            inviter_name = nombre_de_quien_invita(inviter_user, legal)

            invitee_name = None
            if invitation.invitee_user_id:
                invitee_user = await self._user_uow.users.find_by_id(invitation.invitee_user_id)
                if invitee_user:
                    invitee_name = invitee_user.display_name

        # Solo buscar competition si no fue pasado (path DECLINE)
        if not competition_name:
            async with self._uow:
                competition = await self._uow.competitions.find_by_id(invitation.competition_id)
                competition_name = str(competition.name) if competition else "Unknown"

        return RespondInvitationResponseDTO(
            id=invitation.id.value,
            competition_id=invitation.competition_id.value,
            competition_name=competition_name,
            inviter_id=invitation.inviter_id.value,
            inviter_name=inviter_name,
            invitee_email=invitation.invitee_email,
            invitee_user_id=(
                invitation.invitee_user_id.value if invitation.invitee_user_id else None
            ),
            invitee_name=invitee_name,
            status=invitation.status.value,
            personal_message=invitation.personal_message,
            expires_at=invitation.expires_at,
            responded_at=invitation.responded_at,
            created_at=invitation.created_at,
            updated_at=invitation.updated_at,
            enrollment_id=enrollment_id,
        )
