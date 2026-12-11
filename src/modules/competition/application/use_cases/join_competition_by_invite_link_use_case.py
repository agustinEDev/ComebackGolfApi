"""
Caso de Uso: entrar en un torneo con el enlace de invitación de WhatsApp (ADR-066).

El enlace hace de invitación: las mismas reglas que aceptarla (`entrada_aprobada`), pero
sin correo verificado (el enlace prueba que le invitaron). Quien llama ya ha comprobado
el enlace (vivo, no es del propio creador, sin bloqueo).
"""

from src.modules.competition.application.dto.invite_link_entry_dto import (
    JoinCompetitionByLinkRequestDTO,
    JoinCompetitionByLinkResponseDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    EntradaPorEnlaceNoDisponibleError,
)
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.cupo_de_la_competicion import (
    al_entrar_uno,
    exigir_sitio,
)
from src.modules.competition.application.services.entrada_aprobada import (
    aceptar_su_invitacion,
    inscribir_aprobado,
    su_correo_verificado,
)
from src.modules.competition.application.services.genero_obligatorio import exigir_genero
from src.modules.competition.application.services.handicap_obligatorio import exigir_handicap
from src.modules.competition.application.services.inscripcion_que_vuelve import (
    guardar_la_inscripcion,
)
from src.modules.competition.application.services.invitaciones_al_cerrar import (
    AlLlenarse,
    avisar_al_llenarse,
)
from src.modules.competition.application.services.invitado_por_el_organizador import (
    invitado_por_el_organizador,
)
from src.modules.competition.application.services.numero_de_los_invitados import (
    las_que_contaban,
    numeros_de_los_invitados,
)
from src.modules.competition.application.services.plazo_de_inscripcion import (
    PlazoDeInscripcion,
)
from src.modules.competition.application.services.puerta_del_enlace import abierta_al_enlace
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.exceptions.competition_violations import (
    CompetitionFullViolation,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.application.services.cuenta_activa import bloquea_la_cuenta_activa
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.aviso_push import AvisoPush
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada


class JoinCompetitionByInviteLinkUseCase:
    """
    Entra aprobado y con el enlace apuntado en su inscripción:

    - Ya aprobado: no cambia nada (`already_in`), aunque el torneo ya esté cerrado.
    - Le quitó o rechazó el organizador, o hay equipos formados: `CLOSED`.
    - Su solicitud o una inscripción INVITED: se aprueba. Una cerrada: se reutiliza.
    - Su invitación pendiente a ese torneo queda aceptada (como al apuntarse, D14).
    - Cerrado, fuera de plazo, con draft o partidos: `CLOSED`; lleno: `FULL`.
    - Sin género, o sin hándicap en un Stableford o un Medal: su error de perfil, para
      que lo rellene y lo vuelva a intentar.
    - Si el enlace pide aprobar cada entrada (ADR-066): con las mismas puertas, una
      solicitud REQUESTED con el enlace, que no ocupa plaza (`pending_approval`); pulsar
      otra vez da la misma. Si ya le invitó el organizador, entra directo.

    La cuenta se bloquea antes que la competición, como al aceptar (ADR-059); dos a la vez
    por la última plaza se esperan en la fila de la competición y entra uno.
    """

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
        self._actividad = AvisosDeActividad(actividad)
        self._plazo = plazo
        # Los números del icono, en la misma transacción (ADR-063)
        self._buzon = buzon

    async def execute(
        self, request: JoinCompetitionByLinkRequestDTO
    ) -> JoinCompetitionByLinkResponseDTO:
        """
        Raises:
            CompetitionNotFoundError: Si el torneo no existe
            EntradaPorEnlaceNoDisponibleError: `CLOSED` o `FULL`
            GenderRequiredError, HandicapRequiredError: Si le falta eso en su perfil
        """
        competition_id = CompetitionId(request.competition_id)
        user_id = UserId(request.user_id)
        usuarios = self._user_uow.users
        async with self._uow:
            await bloquea_la_cuenta_activa(usuarios, user_id)
            competition = await self._uow.competitions.find_by_id_for_update(competition_id)
            if competition is None:
                raise CompetitionNotFoundError(f"Competition not found: {competition_id}")
            # Con la fila bloqueada se decide con lo de ahora: la ficha leída antes dejó en
            # la sesión sus rondas y si tiene equipos, y pudieron cambiar mientras tanto
            self._uow.olvidar_lo_leido()

            existente = await self._uow.enrollments.find_by_user_and_competition(
                user_id, competition_id
            )
            if existente is not None and existente.status is EnrollmentStatus.APPROVED:
                return JoinCompetitionByLinkResponseDTO(already_in=True)
            pendiente = existente if existente is not None and existente.is_pending() else None
            correo = await su_correo_verificado(usuarios, user_id)
            # Si el organizador ya le invitó (inscripción INVITED o invitación viva a su cuenta
            # o a su correo verificado): eso manda sobre todo lo demás que le cerraría
            invitado = await invitado_por_el_organizador(
                self._uow,
                competition.id,
                user_id,
                correo,
                pendiente,
                quitado_en=existente.removed_at if existente is not None else None,
            )
            # A quien quitó o rechazó el organizador, el enlace no le deja volver; por otra
            # vía (le añade a mano, le invita), sí (Agustín, 10 dic 2026). Con una invitación
            # nueva entra como cualquier invitado, y se le readmite (Agustín, 11 dic 2026)
            if existente is not None and existente.removed_by_organizer and not invitado:
                raise EntradaPorEnlaceNoDisponibleError(EstadoDeLaEntrada.CLOSED)
            # Ni a quien le retiró su invitación (a su cuenta o a su correo verificado):
            # cuenta como quitado hasta que le vuelva a invitar (B2)
            if await self._uow.invitations.la_ultima_esta_retirada(user_id, correo, competition_id):
                raise EntradaPorEnlaceNoDisponibleError(EstadoDeLaEntrada.CLOSED)
            # La misma regla que la ficha: abierta, en plazo, sin equipos formados (el enlace
            # no los deshace, a diferencia de una invitación, B3) y sin el draft abierto
            if not await abierta_al_enlace(self._uow, self._plazo, competition):
                raise EntradaPorEnlaceNoDisponibleError(EstadoDeLaEntrada.CLOSED)

            # Género y hándicap: el estado y el plazo ya los ha mirado `abierta_al_enlace`
            await exigir_genero(usuarios, user_id, es_quien_se_apunta=True)
            await exigir_handicap(usuarios, competition, user_id, es_quien_se_apunta=True)
            try:
                aprobadas = await exigir_sitio(self._uow, competition)
            except CompetitionFullViolation as e:
                raise EntradaPorEnlaceNoDisponibleError(EstadoDeLaEntrada.FULL) from e

            # Pide aprobar cada entrada (solo en un privado: en un público se entra como
            # siempre, decisión del dueño): su solicitud, que no ocupa plaza hasta aprobarla
            # (con la plaza mirada otra vez al aprobar). Si el organizador ya le invitó
            # (inscripción INVITED o invitación pendiente), eso ya es su aprobación
            aprobar = request.requires_approval and not competition.accepts_enrollment_requests()
            if aprobar and not invitado:
                # Ya la tenía: la misma, después de las puertas (cerrado o lleno se dice).
                # No está dentro: `already_in` es solo eso. Si la pidió sin enlace, se
                # queda con este: apagar la aprobación la incluye
                if existente is not None and existente.status is EnrollmentStatus.REQUESTED:
                    if existente.pedida_por_el_enlace(request.invite_link_id):
                        await self._uow.enrollments.update(existente)
                    return JoinCompetitionByLinkResponseDTO(
                        already_in=False, pending_approval=True, repeated_request=True
                    )
                await guardar_la_inscripcion(
                    self._uow,
                    existente,
                    aprobada=False,
                    competition_id=competition.id,
                    user_id=user_id,
                    joined_via_link_id=request.invite_link_id,
                )
                # Una solicitud más por aprobar: el número del organizador (ADR-063)
                await self._buzon.encola([AvisoPush.numero(competition.creator_id)])
                return JoinCompetitionByLinkResponseDTO(already_in=False, pending_approval=True)

            enrollment = await inscribir_aprobado(
                self._uow,
                competition,
                user_id,
                existente,
                pendiente,
                joined_via_link_id=request.invite_link_id,
                readmite=invitado,
            )
            aceptada = await aceptar_su_invitacion(self._uow, usuarios, competition, user_id)
            cerradas = await al_entrar_uno(self._uow, competition, aprobadas)
            await self._numeros(competition, aceptada, cerradas)

        # Ya guardado, lo de Actividad, como al aceptar una invitación
        if aceptada is not None:
            await self._actividad.invitation_answered(aceptada)
        await avisar_al_llenarse(self._actividad, competition, cerradas)
        await self._actividad.enrolled(competition, enrollment, accepted_request=False)
        return JoinCompetitionByLinkResponseDTO(already_in=False)

    async def _numeros(
        self,
        competition: Competition,
        aceptada: Invitation | None,
        llena: AlLlenarse,
    ) -> None:
        """
        Dentro de la transacción, una vez (ADR-063): el del organizador (un inscrito más), el
        suyo si aceptó su invitación y el de los invitados que se quedaron sin plaza.
        """
        invitaciones = [
            *([aceptada] if aceptada is not None else []),
            *las_que_contaban(llena.cerradas, llena.esperaban),
        ]
        await self._buzon.encola(
            await numeros_de_los_invitados(
                invitaciones, self._user_uow.users, {competition.creator_id}
            )
        )
