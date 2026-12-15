"""
Proveedores de los enlaces de invitación por WhatsApp (ADR-066).

Todo sobre la sesión de la petición: entrar con el enlace bloquea y guarda en la
transacción del torneo o de la partida, y el aviso al creador entra con su cola de avisos.
"""

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.dependencies.comun import (
    get_buzon_de_avisos,
    get_competition_activity_publisher,
    get_competition_uow,
    get_db_session,
    get_golf_course_uow,
    get_publish_quick_match_result_use_case,
    get_publish_round_achievements_use_case,
    get_quick_match_uow,
    get_social_uow,
    get_uow,
)
from src.config.settings import settings
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.services.plazo_de_inscripcion import (
    PlazoDeInscripcion,
)
from src.modules.competition.application.use_cases.approve_link_requests_use_case import (
    ApproveLinkRequestsUseCase,
)
from src.modules.competition.application.use_cases.cancel_invitation_use_case import (
    CancelInvitationUseCase,
)
from src.modules.competition.application.use_cases.claim_personal_invitation_use_case import (
    ClaimPersonalInvitationUseCase,
)
from src.modules.competition.application.use_cases.get_competition_invite_card_use_case import (
    GetCompetitionInviteCardUseCase,
)
from src.modules.competition.application.use_cases.join_competition_by_invite_link_use_case import (
    JoinCompetitionByInviteLinkUseCase,
)
from src.modules.competition.application.use_cases.respond_to_invitation_use_case import (
    RespondToInvitationUseCase,
)
from src.modules.competition.application.use_cases.send_personal_invitation_use_case import (
    SendPersonalInvitationUseCase,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.infrastructure.services.competition_timezone_from_course import (
    CompetitionTimezoneFromCourse,
)
from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.invite_link.application.ports.aviso_de_entrada_port import (
    IAvisoDeEntradaPorEnlace,
)
from src.modules.invite_link.application.ports.bloqueos_port import IBloqueosDeLosEnlaces
from src.modules.invite_link.application.ports.destinos_port import IDestinosDeLosEnlaces
from src.modules.invite_link.application.ports.invite_link_signer_port import IInviteLinkSigner
from src.modules.invite_link.application.use_cases.get_my_invite_link_use_case import (
    GetMyInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.join_by_invite_link_use_case import (
    JoinByInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.preview_invite_link_use_case import (
    PreviewInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.revoke_invite_link_use_case import (
    RevokeInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.rotate_invite_link_use_case import (
    RotateInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.set_invite_link_approval_use_case import (
    SetInviteLinkApprovalUseCase,
)
from src.modules.invite_link.domain.repositories.invite_link_unit_of_work_interface import (
    InviteLinkUnitOfWorkInterface,
)
from src.modules.invite_link.infrastructure.adapters.aviso_de_entrada_adapter import (
    AvisoDeEntradaPorEnlaceAdapter,
)
from src.modules.invite_link.infrastructure.adapters.bloqueos_adapter import (
    BloqueosDeLosEnlacesAdapter,
)
from src.modules.invite_link.infrastructure.adapters.bloqueos_en_el_torneo_adapter import (
    BloqueosEnElTorneoAdapter,
)
from src.modules.invite_link.infrastructure.adapters.bloqueos_en_la_partida_adapter import (
    BloqueosEnLaPartidaAdapter,
)
from src.modules.invite_link.infrastructure.adapters.destinos_adapter import (
    DestinosDeLosEnlacesAdapter,
)
from src.modules.invite_link.infrastructure.adapters.enlaces_de_las_invitaciones_adapter import (
    EnlacesDeLasInvitacionesAdapter,
)
from src.modules.invite_link.infrastructure.persistence.sqlalchemy.invite_link_unit_of_work import (
    SQLAlchemyInviteLinkUnitOfWork,
)
from src.modules.invite_link.infrastructure.security.hmac_invite_link_signer import (
    HmacInviteLinkSigner,
)
from src.modules.quick_match.application.use_cases.check_slot_tee_use_case import (
    CheckSlotTeeUseCase,
)
from src.modules.quick_match.application.use_cases.claim_reserved_slot_use_case import (
    ClaimReservedSlotUseCase,
)
from src.modules.quick_match.application.use_cases.get_quick_match_invite_card_use_case import (
    GetQuickMatchInviteCardUseCase,
)
from src.modules.quick_match.application.use_cases.publish_claimed_slot_use_case import (
    PublishClaimedSlotUseCase,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.social.application.use_cases.publish_invite_link_joined_use_case import (
    PublishInviteLinkJoinedUseCase,
)
from src.modules.social.application.use_cases.publish_quick_match_result_use_case import (
    PublishQuickMatchResultUseCase,
)
from src.modules.social.application.use_cases.publish_round_achievements_use_case import (
    PublishRoundAchievementsUseCase,
)
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.social.infrastructure.adapters.quick_match_achievements_publisher import (
    QuickMatchAchievementsPublisher,
)
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.shared.infrastructure.http.dominio_de_las_cookies import web_principal


def _plazo_de_los_enlaces(
    golf_course_uow: GolfCourseUnitOfWorkInterface, competition_uow: CompetitionUnitOfWorkInterface
) -> PlazoDeInscripcion:
    """El plazo de inscripción, montado como `get_plazo_de_inscripcion`, en un solo sitio."""
    return PlazoDeInscripcion(
        CompetitionTimezoneFromCourse(golf_course_uow.golf_courses, competition_uow.competitions)
    )


def get_invite_link_uow(
    session: AsyncSession = Depends(get_db_session),
) -> InviteLinkUnitOfWorkInterface:
    """La unidad de trabajo de los enlaces, sobre la sesión de la petición."""
    return SQLAlchemyInviteLinkUnitOfWork(session)


def get_invite_link_signer() -> IInviteLinkSigner:
    """El token, con la clave derivada de SECRET_KEY: sin variable nueva en Render."""
    return HmacInviteLinkSigner(settings.SECRET_KEY)


def get_sitio_de_los_enlaces() -> str:
    """La dirección principal del front, la primera de FRONTEND_URL (ADR-055)."""
    return web_principal(settings.FRONTEND_URL)


def get_destinos_de_los_enlaces(
    competition_uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    actividad: CompetitionActivityPublisherInterface = Depends(get_competition_activity_publisher),
    buzon: IBuzonDeAvisos = Depends(get_buzon_de_avisos),
    quick_match_uow: QuickMatchUnitOfWorkInterface = Depends(get_quick_match_uow),
    golf_course_uow: GolfCourseUnitOfWorkInterface = Depends(get_golf_course_uow),
    social_uow: SocialUnitOfWorkInterface = Depends(get_social_uow),
    logros: PublishRoundAchievementsUseCase = Depends(get_publish_round_achievements_use_case),
    resultado: PublishQuickMatchResultUseCase = Depends(get_publish_quick_match_result_use_case),
) -> IDestinosDeLosEnlaces:
    """
    Los torneos y las partidas rápidas, con sus casos de uso. El plazo de inscripción se
    monta aquí, igual que `get_plazo_de_inscripcion`: este submódulo solo importa de
    `comun` (contrato de import-linter).
    """
    # Lo de quien ocupa el hueco de una terminada sale con la sesión de Actividad, después
    # de guardar, como al terminarla (ADR-066)
    publicador = QuickMatchAchievementsPublisher(logros, resultado)
    plazo = _plazo_de_los_enlaces(golf_course_uow, competition_uow)
    return DestinosDeLosEnlacesAdapter(
        GetCompetitionInviteCardUseCase(competition_uow, plazo, usuarios=user_uow.users),
        JoinCompetitionByInviteLinkUseCase(
            competition_uow, user_uow, actividad=actividad, plazo=plazo, buzon=buzon
        ),
        GetQuickMatchInviteCardUseCase(quick_match_uow),
        golf_course_uow,
        ClaimReservedSlotUseCase(
            quick_match_uow,
            user_uow,
            bloqueos=BloqueosEnLaPartidaAdapter(social_uow),
            buzon=buzon,
            campos=golf_course_uow,
        ),
        PublishClaimedSlotUseCase(quick_match_uow, publicador),
        ApproveLinkRequestsUseCase(
            competition_uow,
            user_uow.users,
            BloqueosEnElTorneoAdapter(social_uow),
            actividad=actividad,
            plazo=plazo,
            buzon=buzon,
        ),
        CheckSlotTeeUseCase(quick_match_uow, campos=golf_course_uow),
        # La invitación personal de un torneo, aceptada con las reglas de siempre (ADR-067)
        ClaimPersonalInvitationUseCase(
            competition_uow,
            RespondToInvitationUseCase(
                competition_uow, user_uow, actividad=actividad, plazo=plazo, buzon=buzon
            ),
            buzon,
            user_uow.users,
            plazo,
        ),
    )


def get_bloqueos_de_los_enlaces(
    social_uow: SocialUnitOfWorkInterface = Depends(get_social_uow),
) -> IBloqueosDeLosEnlaces:
    """Los bloqueos entre usuarios, de social."""
    return BloqueosDeLosEnlacesAdapter(social_uow)


def get_aviso_de_entrada_por_enlace(
    social_uow: SocialUnitOfWorkInterface = Depends(get_social_uow),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    buzon: IBuzonDeAvisos = Depends(get_buzon_de_avisos),
) -> IAvisoDeEntradaPorEnlace:
    """«Juan se ha unido con tu enlace», con su aviso al móvil en la misma transacción."""
    return AvisoDeEntradaPorEnlaceAdapter(
        PublishInviteLinkJoinedUseCase(social_uow, user_uow, buzon=buzon)
    )


def get_get_my_invite_link_use_case(
    uow: InviteLinkUnitOfWorkInterface = Depends(get_invite_link_uow),
    destinos: IDestinosDeLosEnlaces = Depends(get_destinos_de_los_enlaces),
    firma: IInviteLinkSigner = Depends(get_invite_link_signer),
    sitio: str = Depends(get_sitio_de_los_enlaces),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
) -> GetMyInviteLinkUseCase:
    """El enlace del creador, o uno nuevo, con su cuenta bloqueada (ADR-059)."""
    return GetMyInviteLinkUseCase(uow, destinos, firma, sitio, user_uow)


def get_rotate_invite_link_use_case(
    uow: InviteLinkUnitOfWorkInterface = Depends(get_invite_link_uow),
    destinos: IDestinosDeLosEnlaces = Depends(get_destinos_de_los_enlaces),
    firma: IInviteLinkSigner = Depends(get_invite_link_signer),
    sitio: str = Depends(get_sitio_de_los_enlaces),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
) -> RotateInviteLinkUseCase:
    """Sacar otro enlace, si el destino sigue siendo suyo, con su cuenta bloqueada."""
    return RotateInviteLinkUseCase(uow, destinos, firma, sitio, user_uow)


def get_revoke_invite_link_use_case(
    uow: InviteLinkUnitOfWorkInterface = Depends(get_invite_link_uow),
) -> RevokeInviteLinkUseCase:
    """Anular el enlace."""
    return RevokeInviteLinkUseCase(uow)


def get_set_invite_link_approval_use_case(
    uow: InviteLinkUnitOfWorkInterface = Depends(get_invite_link_uow),
    destinos: IDestinosDeLosEnlaces = Depends(get_destinos_de_los_enlaces),
    firma: IInviteLinkSigner = Depends(get_invite_link_signer),
    sitio: str = Depends(get_sitio_de_los_enlaces),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    aviso: IAvisoDeEntradaPorEnlace = Depends(get_aviso_de_entrada_por_enlace),
) -> SetInviteLinkApprovalUseCase:
    """
    Pedir (o dejar de pedir) que el organizador apruebe cada entrada (ADR-066): solo en
    su torneo privado y con su cuenta bloqueada; al apagarla, las solicitudes entran solas.
    """
    return SetInviteLinkApprovalUseCase(uow, destinos, firma, sitio, user_uow, aviso)


def get_preview_invite_link_use_case(
    uow: InviteLinkUnitOfWorkInterface = Depends(get_invite_link_uow),
    destinos: IDestinosDeLosEnlaces = Depends(get_destinos_de_los_enlaces),
    firma: IInviteLinkSigner = Depends(get_invite_link_signer),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
) -> PreviewInviteLinkUseCase:
    """La vista previa sin sesión (y la tarjeta de WhatsApp)."""
    return PreviewInviteLinkUseCase(uow, destinos, firma, user_uow)


def get_join_by_invite_link_use_case(
    uow: InviteLinkUnitOfWorkInterface = Depends(get_invite_link_uow),
    destinos: IDestinosDeLosEnlaces = Depends(get_destinos_de_los_enlaces),
    firma: IInviteLinkSigner = Depends(get_invite_link_signer),
    bloqueos: IBloqueosDeLosEnlaces = Depends(get_bloqueos_de_los_enlaces),
    aviso: IAvisoDeEntradaPorEnlace = Depends(get_aviso_de_entrada_por_enlace),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
) -> JoinByInviteLinkUseCase:
    """Entrar con el enlace: si quien invita sigue activo y con la fila del enlace bloqueada."""
    return JoinByInviteLinkUseCase(uow, destinos, firma, bloqueos, aviso, user_uow)


def get_send_personal_invitation_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    golf_course_uow: GolfCourseUnitOfWorkInterface = Depends(get_golf_course_uow),
    actividad: CompetitionActivityPublisherInterface = Depends(get_competition_activity_publisher),
) -> SendPersonalInvitationUseCase:
    """
    Invitar por WhatsApp a un torneo (ADR-067): sin correo ni cupo de correos; el plazo,
    montado aquí como en los destinos (este submódulo solo importa de `comun`).
    """
    return SendPersonalInvitationUseCase(
        uow, user_uow, actividad=actividad, plazo=_plazo_de_los_enlaces(golf_course_uow, uow)
    )


def get_cancel_invitation_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
    actividad: CompetitionActivityPublisherInterface = Depends(get_competition_activity_publisher),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    buzon: IBuzonDeAvisos = Depends(get_buzon_de_avisos),
    session: AsyncSession = Depends(get_db_session),
) -> CancelInvitationUseCase:
    """
    Proveedor del caso de uso CancelInvitationUseCase (BE #359): retirar una personal anula
    su enlace en la misma sesión (ADR-067).
    """
    return CancelInvitationUseCase(
        uow,
        actividad=actividad,
        usuarios=user_uow.users,
        buzon=buzon,
        enlaces=EnlacesDeLasInvitacionesAdapter(SQLAlchemyInviteLinkUnitOfWork(session)),
    )
