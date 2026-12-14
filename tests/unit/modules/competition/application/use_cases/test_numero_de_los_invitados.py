"""
El número del icono del invitado cuando su invitación deja de contar (ADR-063, la PR que
sigue a la #131).

Una invitación por contestar cuenta en el número de su cuenta y en el de la cuenta que
tiene **verificado** su correo (F-07). Al responderla, retirarla o cerrarse, el BADGE va a
los dos **en la transacción de la invitación**, una sola vez: también al invitado solo por
correo, que no tiene aviso en Actividad.

    #    lo que pasa con la invitación                     | BADGE en su transacción a
    -----|-------------------------------------------------|-------------------------------
    V1   el invitado por correo la rechaza                 | esa cuenta
    V2   el invitado por correo la acepta                  | esa cuenta y el organizador
    V3   la acepta con la inscripción cerrada (espera)     | esa cuenta (fase 1, guardada)
    V4   el organizador la retira                          | la cuenta verificada del correo
    V5   ... y el correo no está verificado                | nadie (no le contaba)
    V5b  la de una cuenta, con su correo sin verificar     | esa cuenta (cuenta por su id)
    V6   se cierra la inscripción (a mano)                 | el invitado, organizador, inscritos
    V7   se nombran los capitanes (cierra)                 | el invitado, organizador, capitanes
    V7b  ... y luego se cambia uno                         | también el capitán que deja de serlo
    V8   aprobar una solicitud llena la última plaza       | organizador y el invitado
    V9   apuntarse a la última plaza                       | organizador y el invitado
    V9b  el invitado por correo se apunta a la pública     | él (su invitación queda aceptada)
    V10  se cancela la competición                         | el invitado (y los demás)
    V11  rechaza una que esperaba (no contaba)             | no a ella
    V12  la acepta con la competición en juego (sin plaza) | esa cuenta (fase 1, guardada)
    V13  se intenta retirar una ya respondida              | nadie, ni un `encola`
    V14  se retira una que esperaba (no contaba)           | no a ella
    V15  la inscripción la cierra el plazo                 | como a mano
    V16  el organizador rechaza una solicitud              | solo el organizador
    V17  se llena cerrada: la que esperaba queda sin plaza | no a ella (no contaba)
    V18  se cierra una en juego con una pendiente colada   | también a ella
    V19  al cerrar, una pendiente ya caducada              | no a ella (ya no contaba)
    V20  al llenarse, otra pendiente ya caducada           | no a su invitado
    V21  responder una ya caducada                         | no a ella
    V22  retirar una ya caducada por la hora               | no a ella (ya no contaba)
"""

from datetime import date, timedelta
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.competition_dto import (
    CancelCompetitionRequestDTO,
    CloseEnrollmentsRequestDTO,
    CreateCompetitionRequestDTO,
    NameCaptainsRequestDTO,
)
from src.modules.competition.application.dto.enrollment_dto import (
    HandleEnrollmentRequestDTO,
    RequestEnrollmentRequestDTO,
)
from src.modules.competition.application.dto.invitation_dto import RespondInvitationRequestDTO
from src.modules.competition.application.exceptions import (
    InvitationNotFoundError,
)
from src.modules.competition.application.use_cases.cancel_competition_use_case import (
    CancelCompetitionUseCase,
)
from src.modules.competition.application.use_cases.cancel_invitation_use_case import (
    CancelInvitationUseCase,
)
from src.modules.competition.application.use_cases.close_enrollments_use_case import (
    CloseEnrollmentsUseCase,
)
from src.modules.competition.application.use_cases.create_competition_use_case import (
    CreateCompetitionUseCase,
)
from src.modules.competition.application.use_cases.handle_enrollment_use_case import (
    HandleEnrollmentUseCase,
)
from src.modules.competition.application.use_cases.name_captains_use_case import (
    NameCaptainsUseCase,
)
from src.modules.competition.application.use_cases.request_enrollment_use_case import (
    RequestEnrollmentUseCase,
)
from src.modules.competition.application.use_cases.respond_to_invitation_use_case import (
    RespondToInvitationUseCase,
)
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.exceptions.competition_violations import (
    InvalidInvitationStatusViolation,
    InvitationNoRoomViolation,
    InvitationOnHoldViolation,
)
from src.modules.competition.domain.services.location_builder import LocationBuilder
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.date_range import DateRange
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.visibility import Visibility
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.aviso_push import PushKind
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as UsuariosEnMemoria,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.gender import Gender
from tests.unit.modules.competition.application.use_cases.helpers import (
    USUARIOS_CON_GENERO,
    create_approved_enrollment,
    set_competition_status,
)

pytestmark = pytest.mark.asyncio


class Buzon:
    """Apunta cada `encola`: a quién y si la transacción seguía abierta."""

    def __init__(self, uow: InMemoryUnitOfWork):
        self._uow = uow
        self.llamadas: list[tuple[set[UserId], bool]] = []

    async def encola(self, avisos):
        assert all(a.kind is PushKind.BADGE and a.actor_id is None for a in avisos)
        self.llamadas.append(({a.user_id for a in avisos}, not self._uow.committed))
        return len(avisos)

    async def traslada_origenes(self, de_a):
        return None

    @property
    def una_dentro(self) -> set[UserId]:
        """A quién, comprobando que fue UNA llamada y dentro de la transacción."""
        [(usuarios, dentro)] = self.llamadas
        assert dentro
        return usuarios


class Escena:
    """Una Ryder abierta, un inscrito y una invitación solo por correo."""

    def __init__(self, uow, usuarios, comp_id, organizador, otro, invitada, invitacion):
        self.uow = uow
        self.usuarios = usuarios
        self.comp_id = comp_id
        self.organizador = organizador
        self.otro = otro
        self.invitada = invitada
        self.invitacion = invitacion


async def _cuenta(usuarios, verificada: bool) -> User:
    cuenta = User.create(
        first_name="Eva",
        last_name="Gil",
        email_str=f"eva_{uuid4().hex[:6]}@example.com",
        plain_password="SecureP@ssw0rd123",
        gender=Gender.FEMALE,
    )
    if verificada:
        cuenta.confirm_email_ownership()
    async with usuarios:
        await usuarios.users.save(cuenta)
        await usuarios.commit()
    return cuenta


async def _escena(verificada: bool = True, plazas: int = 24) -> Escena:
    uow, usuarios = InMemoryUnitOfWork(), UsuariosEnMemoria()
    organizador, otro = UserId(uuid4()), UserId(uuid4())
    creada = await CreateCompetitionUseCase(
        uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
    ).execute(
        CreateCompetitionRequestDTO(
            name="Copa",
            start_date=date(2027, 6, 1),
            end_date=date(2027, 6, 3),
            main_country="ES",
            play_mode="SCRATCH",
            max_players=plazas,
        ),
        organizador,
    )
    comp_id = CompetitionId(creada.id)
    await create_approved_enrollment(uow, creada.id, otro)
    invitada = await _cuenta(usuarios, verificada)
    invitacion = Invitation.create(
        id=InvitationId.generate(),
        competition_id=comp_id,
        inviter_id=organizador,
        invitee_email=str(invitada.email),
        invitee_user_id=None,
    )
    async with uow:
        await uow.invitations.add(invitacion)
    return Escena(uow, usuarios, comp_id, organizador, otro, invitada, invitacion)


def _responde(e: Escena, buzon, accion: str):
    return RespondToInvitationUseCase(e.uow, e.usuarios, buzon=buzon).execute(
        RespondInvitationRequestDTO(
            invitation_id=e.invitacion.id.value, user_id=e.invitada.id.value, action=accion
        )
    )


async def test_v1_el_invitado_por_correo_la_rechaza():
    """Given una invitación por correo / When la rechaza / Then BADGE a esa cuenta, dentro."""
    e = await _escena()
    buzon = Buzon(e.uow)

    await _responde(e, buzon, "DECLINE")

    assert buzon.una_dentro == {e.invitada.id}


async def test_v2_la_acepta_y_tambien_el_organizador():
    """Given una invitación por correo / When la acepta / Then BADGE a ella y al organizador."""
    e = await _escena()
    buzon = Buzon(e.uow)

    await _responde(e, buzon, "ACCEPT")

    assert buzon.una_dentro == {e.invitada.id, e.organizador}


async def test_v3_aceptarla_cerrada_la_deja_esperando_y_avisa_en_la_fase_1():
    """
    Given una pendiente en una competición ya cerrada
    When la acepta
    Then espera (error), y su número baja: BADGE en la transacción que la guarda
    """
    e = await _escena()
    await set_competition_status(e.uow, e.comp_id.value, "CLOSED")
    buzon = Buzon(e.uow)

    with pytest.raises(InvitationOnHoldViolation):
        await _responde(e, buzon, "ACCEPT")

    assert buzon.una_dentro == {e.invitada.id}


async def test_v4_el_organizador_la_retira():
    """Given una invitación por correo / When se retira / Then BADGE a la cuenta verificada."""
    e = await _escena()
    buzon = Buzon(e.uow)

    await CancelInvitationUseCase(e.uow, usuarios=e.usuarios.users, buzon=buzon).execute(
        e.invitacion.id.value, e.organizador.value
    )

    assert buzon.una_dentro == {e.invitada.id}


async def test_v5_con_el_correo_sin_verificar_no_avisa_a_nadie():
    """Given el correo sin verificar / When se retira / Then nadie: no le contaba."""
    e = await _escena(verificada=False)
    buzon = Buzon(e.uow)

    await CancelInvitationUseCase(e.uow, usuarios=e.usuarios.users, buzon=buzon).execute(
        e.invitacion.id.value, e.organizador.value
    )

    assert all(usuarios == set() for usuarios, _ in buzon.llamadas)


async def test_v5b_la_de_una_cuenta_le_cuenta_aunque_no_haya_verificado_el_correo():
    """Given una invitación a la cuenta, sin verificar / When se retira / Then su BADGE."""
    e = await _escena(verificada=False)
    async with e.uow:
        invitacion = await e.uow.invitations.find_by_id(e.invitacion.id)
        invitacion._invitee_user_id = e.invitada.id
        await e.uow.invitations.update(invitacion)
    buzon = Buzon(e.uow)

    await CancelInvitationUseCase(e.uow, usuarios=e.usuarios.users, buzon=buzon).execute(
        e.invitacion.id.value, e.organizador.value
    )

    assert buzon.una_dentro == {e.invitada.id}


async def test_v4_quien_no_puede_retirarla_no_encola_nada():
    """Given otro jugador / When intenta retirarla / Then 404 y ni un aviso."""
    e = await _escena()
    buzon = Buzon(e.uow)

    with pytest.raises(InvitationNotFoundError):
        await CancelInvitationUseCase(e.uow, usuarios=e.usuarios.users, buzon=buzon).execute(
            e.invitacion.id.value, uuid4()
        )

    assert buzon.llamadas == []


async def test_v6_cerrar_la_inscripcion():
    """Given una pendiente por correo / When se cierra / Then ella, el organizador y los inscritos (ya se juega)."""
    e = await _escena()
    buzon = Buzon(e.uow)

    await CloseEnrollmentsUseCase(e.uow, e.usuarios.users, buzon=buzon).execute(
        CloseEnrollmentsRequestDTO(competition_id=e.comp_id.value), e.organizador
    )

    assert buzon.una_dentro == {e.invitada.id, e.organizador, e.otro}


async def test_v7_nombrar_a_los_capitanes_cierra_y_avisa():
    """
    Given una Ryder abierta con una pendiente por correo
    When se nombran los capitanes (cierra la inscripción)
    Then BADGE al invitado, al organizador y a los capitanes, una vez
    """
    e = await _escena()
    buzon = Buzon(e.uow)

    await NameCaptainsUseCase(e.uow, usuarios=_Usuarios(e), buzon=buzon).execute(
        NameCaptainsRequestDTO(
            competition_id=e.comp_id.value,
            team_a_captain_id=e.organizador.value,
            team_b_captain_id=e.otro.value,
        ),
        e.organizador,
    )

    assert buzon.una_dentro == {e.invitada.id, e.organizador, e.otro}


class _Usuarios:
    """Las cuentas de la escena, y cualquier otra activa (los capitanes)."""

    def __init__(self, e: Escena):
        self._e = e

    async def find_by_emails(self, emails):
        return await self._e.usuarios.users.find_by_emails(emails)

    async def lock_active(self, _user_id):
        return True

    async def find_by_id(self, user_id):
        # La invitada, tal cual (su correo verificado); los demás, con género
        cuenta = await self._e.usuarios.users.find_by_id(user_id)
        return cuenta or await USUARIOS_CON_GENERO.find_by_id(user_id)


async def _nombra(e: Escena, a: UserId, b: UserId, buzon=None):
    kwargs = {"buzon": buzon} if buzon is not None else {}
    await NameCaptainsUseCase(e.uow, usuarios=_Usuarios(e), **kwargs).execute(
        NameCaptainsRequestDTO(
            competition_id=e.comp_id.value, team_a_captain_id=a.value, team_b_captain_id=b.value
        ),
        e.organizador,
    )


async def test_v7b_cambiar_un_capitan_avisa_tambien_al_que_deja_de_serlo():
    """
    Given capitanes el organizador y otro, ya cerrada
    When se cambia a otro por un tercer inscrito
    Then BADGE también a otro (sus sobres se van), una vez
    """
    e = await _escena()
    tercero = UserId(uuid4())
    await create_approved_enrollment(e.uow, e.comp_id.value, tercero)
    await _nombra(e, e.organizador, e.otro)
    buzon = Buzon(e.uow)

    await _nombra(e, e.organizador, tercero, buzon)

    assert buzon.una_dentro == {e.organizador, e.otro, tercero}


async def _publica(e: Escena) -> None:
    async with e.uow:
        competicion = await e.uow.competitions.find_by_id(e.comp_id)
        # Pública y por jugar: si no, la fecha la rechaza antes
        empieza = ahora_utc_sin_zona().date() + timedelta(days=30)
        competicion.update_info(
            visibility=Visibility.PUBLIC, dates=DateRange(empieza, empieza + timedelta(days=2))
        )
        await e.uow.competitions.update(competicion)


async def test_v9b_el_invitado_por_correo_se_apunta_y_la_acepta():
    """Given una invitación por correo / When se apunta él a la pública / Then su BADGE."""
    e = await _escena()
    await _publica(e)
    buzon = Buzon(e.uow)

    await RequestEnrollmentUseCase(e.uow, _Usuarios(e), buzon=buzon).execute(
        RequestEnrollmentRequestDTO(
            competition_id=e.comp_id.value, user_id=e.invitada.id.value, tee_color="YELLOW"
        )
    )

    assert buzon.una_dentro == {e.organizador, e.invitada.id}


async def test_v8_aprobar_la_ultima_plaza_la_cierra():
    """
    Given tres plazas, dos inscritos (organizador y otro) y una solicitud, y una invitación por correo pendiente
    When se aprueba la solicitud (se llena)
    Then la invitación se queda sin plaza: BADGE al organizador y al invitado
    """
    e = await _escena(plazas=3)
    jugador = UserId(uuid4())
    solicitud = Enrollment.request(
        id=EnrollmentId.generate(), competition_id=e.comp_id, user_id=jugador
    )
    async with e.uow:
        await e.uow.enrollments.add(solicitud)
    buzon = Buzon(e.uow)

    await HandleEnrollmentUseCase(e.uow, _Usuarios(e), buzon=buzon).execute(
        HandleEnrollmentRequestDTO(enrollment_id=solicitud.id.value, action="APPROVE"),
        e.organizador,
    )

    assert buzon.una_dentro == {e.organizador, e.invitada.id}


async def test_v9_apuntarse_a_la_ultima_plaza_la_cierra():
    """
    Given tres plazas, dos inscritos y una invitación por correo pendiente
    When otro jugador se apunta a la pública y la llena
    Then BADGE al organizador y al invitado
    """
    e = await _escena(plazas=3)
    async with e.uow:
        competicion = await e.uow.competitions.find_by_id(e.comp_id)
        # Pública y por jugar: si no, la fecha la rechaza antes
        empieza = ahora_utc_sin_zona().date() + timedelta(days=30)
        competicion.update_info(
            visibility=Visibility.PUBLIC, dates=DateRange(empieza, empieza + timedelta(days=2))
        )
        await e.uow.competitions.update(competicion)
    jugador = UserId(uuid4())
    buzon = Buzon(e.uow)

    await RequestEnrollmentUseCase(e.uow, _Usuarios(e), buzon=buzon).execute(
        RequestEnrollmentRequestDTO(
            competition_id=e.comp_id.value, user_id=jugador.value, tee_color="YELLOW"
        )
    )

    assert e.invitada.id in buzon.una_dentro


async def test_v10_cancelar_la_competicion():
    """Given una pendiente por correo / When se cancela / Then su invitado entre los avisados."""
    e = await _escena()
    buzon = Buzon(e.uow)

    await CancelCompetitionUseCase(e.uow, usuarios=e.usuarios.users, buzon=buzon).execute(
        CancelCompetitionRequestDTO(competition_id=e.comp_id.value), e.organizador
    )

    assert {e.invitada.id, e.organizador, e.otro} <= buzon.una_dentro


async def _cierra(e: Escena) -> None:
    await CloseEnrollmentsUseCase(e.uow, e.usuarios.users).execute(
        CloseEnrollmentsRequestDTO(competition_id=e.comp_id.value), e.organizador
    )


def _sin(buzon: Buzon, quien: UserId) -> bool:
    return all(quien not in usuarios for usuarios, _ in buzon.llamadas)


async def test_v11_rechazar_una_que_esperaba_no_le_avisa():
    """Given una invitación en espera (cerrada) / When la rechaza / Then no le cambia el número."""
    e = await _escena()
    await _cierra(e)
    buzon = Buzon(e.uow)

    await _responde(e, buzon, "DECLINE")

    assert _sin(buzon, e.invitada.id)


async def test_v12_aceptarla_en_juego_se_queda_sin_plaza_y_avisa():
    """Given una pendiente con la competición en juego / When la acepta / Then sin plaza y BADGE."""
    e = await _escena()
    await set_competition_status(e.uow, e.comp_id.value, "IN_PROGRESS")
    buzon = Buzon(e.uow)

    with pytest.raises(InvitationNoRoomViolation):
        await _responde(e, buzon, "ACCEPT")

    assert buzon.una_dentro == {e.invitada.id}


async def test_v13_retirar_una_ya_respondida_no_encola():
    """Given una invitación rechazada / When se intenta retirar / Then error y ni un `encola`."""
    e = await _escena()
    await _responde(e, Buzon(e.uow), "DECLINE")
    buzon = Buzon(e.uow)

    with pytest.raises(InvalidInvitationStatusViolation):
        await CancelInvitationUseCase(e.uow, usuarios=e.usuarios.users, buzon=buzon).execute(
            e.invitacion.id.value, e.organizador.value
        )

    assert buzon.llamadas == []


async def test_v14_retirar_una_que_esperaba_no_le_avisa():
    """Given una invitación en espera / When se retira / Then no le cambia el número."""
    e = await _escena()
    await _cierra(e)
    buzon = Buzon(e.uow)

    await CancelInvitationUseCase(e.uow, usuarios=e.usuarios.users, buzon=buzon).execute(
        e.invitacion.id.value, e.organizador.value
    )

    assert _sin(buzon, e.invitada.id)


class _PlazoQueToca:
    async def le_toca_cerrarse(self, _competition):
        return True


async def test_v15_cerrarla_por_el_plazo_avisa_como_a_mano():
    """Given una pendiente por correo / When la cierra el plazo / Then como a mano."""
    e = await _escena()
    buzon = Buzon(e.uow)

    await CloseEnrollmentsUseCase(
        e.uow, e.usuarios.users, plazo=_PlazoQueToca(), buzon=buzon
    ).cerrar_por_el_plazo(e.comp_id)

    assert buzon.una_dentro == {e.invitada.id, e.organizador, e.otro}


async def _solicitud(e: Escena) -> Enrollment:
    solicitud = Enrollment.request(
        id=EnrollmentId.generate(), competition_id=e.comp_id, user_id=UserId(uuid4())
    )
    async with e.uow:
        await e.uow.enrollments.add(solicitud)
    return solicitud


async def test_v16_rechazar_una_solicitud_solo_avisa_al_organizador():
    """Given una solicitud / When el organizador la rechaza / Then solo su número."""
    e = await _escena()
    solicitud = await _solicitud(e)
    buzon = Buzon(e.uow)

    await HandleEnrollmentUseCase(e.uow, _Usuarios(e), buzon=buzon).execute(
        HandleEnrollmentRequestDTO(enrollment_id=solicitud.id.value, action="REJECT"),
        e.organizador,
    )

    assert buzon.una_dentro == {e.organizador}


async def test_v17_llenarse_cerrada_no_avisa_a_la_que_esperaba():
    """
    Given tres plazas, dos inscritos, cerrada con la invitación en espera y una solicitud
    When se aprueba (se llena) y la que esperaba se queda sin plaza
    Then no le cambia el número: no contaba
    """
    e = await _escena(plazas=3)
    solicitud = await _solicitud(e)
    await _cierra(e)
    buzon = Buzon(e.uow)

    await HandleEnrollmentUseCase(e.uow, _Usuarios(e), buzon=buzon).execute(
        HandleEnrollmentRequestDTO(enrollment_id=solicitud.id.value, action="APPROVE"),
        e.organizador,
    )

    assert buzon.una_dentro == {e.organizador}


async def _caduca(uow, invitacion: Invitation) -> None:
    async with uow:
        guardada = await uow.invitations.find_by_id(invitacion.id)
        guardada._expires_at = ahora_utc_sin_zona() - timedelta(minutes=1)
        await uow.invitations.update(guardada)


async def test_v18_cerrar_una_en_juego_con_una_pendiente_le_avisa():
    """Given en juego con una pendiente por correo / When se cierra / Then también a ella."""
    e = await _escena()
    await set_competition_status(e.uow, e.comp_id.value, "IN_PROGRESS")
    buzon = Buzon(e.uow)

    await CloseEnrollmentsUseCase(e.uow, e.usuarios.users, buzon=buzon).execute(
        CloseEnrollmentsRequestDTO(competition_id=e.comp_id.value), e.organizador
    )

    assert e.invitada.id in buzon.una_dentro


async def test_v19_al_cerrar_una_ya_caducada_no_le_avisa():
    """Given la pendiente ya caducada / When se cierra / Then no a ella: el organizador y los inscritos."""
    e = await _escena()
    await _caduca(e.uow, e.invitacion)
    buzon = Buzon(e.uow)

    await CloseEnrollmentsUseCase(e.uow, e.usuarios.users, buzon=buzon).execute(
        CloseEnrollmentsRequestDTO(competition_id=e.comp_id.value), e.organizador
    )

    assert buzon.una_dentro == {e.organizador, e.otro}


async def test_v20_al_llenarse_otra_ya_caducada_no_avisa_a_su_invitado():
    """
    Given tres plazas, dos inscritos, la invitación por correo y otra a una cuenta, caducada
    When la primera se acepta (se llena)
    Then el de la caducada no recibe nada: ya no le contaba
    """
    e = await _escena(plazas=3)
    otro_invitado = UserId(uuid4())
    caducada = Invitation.create(
        id=InvitationId.generate(),
        competition_id=e.comp_id,
        inviter_id=e.organizador,
        invitee_email="otro@example.com",
        invitee_user_id=otro_invitado,
    )
    async with e.uow:
        await e.uow.invitations.add(caducada)
    await _caduca(e.uow, caducada)
    buzon = Buzon(e.uow)

    await _responde(e, buzon, "ACCEPT")

    assert buzon.una_dentro == {e.invitada.id, e.organizador}


async def test_v21_responder_una_ya_caducada_no_le_avisa():
    """Given la invitación ya caducada / When la rechaza / Then error y su número no cambia."""
    e = await _escena()
    await _caduca(e.uow, e.invitacion)
    buzon = Buzon(e.uow)

    with pytest.raises(InvalidInvitationStatusViolation):
        await _responde(e, buzon, "DECLINE")

    assert _sin(buzon, e.invitada.id)


async def test_v22_retirar_una_ya_caducada_no_le_avisa():
    """Given la invitación ya caducada por la hora / When se intenta retirar / Then nada."""
    e = await _escena()
    await _caduca(e.uow, e.invitacion)
    buzon = Buzon(e.uow)

    with pytest.raises(InvalidInvitationStatusViolation):
        await CancelInvitationUseCase(e.uow, usuarios=e.usuarios.users, buzon=buzon).execute(
            e.invitacion.id.value, e.organizador.value
        )

    assert _sin(buzon, e.invitada.id)


async def _solicitud_de_la_invitada(e: Escena) -> Enrollment:
    solicitud = Enrollment.request(
        id=EnrollmentId.generate(), competition_id=e.comp_id, user_id=e.invitada.id
    )
    async with e.uow:
        await e.uow.enrollments.add(solicitud)
    return solicitud


@pytest.mark.parametrize("verificada", [True, False])
async def test_v23_rechazar_retira_su_invitacion_y_su_numero(verificada):
    """
    Given la invitada, con su invitación a su correo y su propia solicitud (ADR-066)
    When el organizador la rechaza
    Then con el correo verificado: retirada y su número en la misma llamada que el del
         organizador; sin verificar, su invitación se queda y solo el del organizador
    """
    from src.modules.competition.domain.value_objects.invitation_status import (
        InvitationStatus,
    )

    e = await _escena(verificada=verificada)
    solicitud = await _solicitud_de_la_invitada(e)
    buzon = Buzon(e.uow)

    await HandleEnrollmentUseCase(e.uow, _Usuarios(e), buzon=buzon).execute(
        HandleEnrollmentRequestDTO(enrollment_id=solicitud.id.value, action="REJECT"),
        e.organizador,
    )

    esperado = {e.organizador, e.invitada.id} if verificada else {e.organizador}
    assert buzon.una_dentro == esperado
    async with e.uow:
        invitacion = await e.uow.invitations.find_by_id(e.invitacion.id)
    assert invitacion.status is (
        InvitationStatus.CANCELLED if verificada else InvitationStatus.PENDING
    )


async def test_v24_quitar_retira_su_invitacion_con_aviso_y_numero():
    """
    Given la invitada dentro (aprobada) con una invitación pendiente a su cuenta (ADR-066)
    When el organizador la quita
    Then retirada como al retirarla él: su número encolado y `invitation_withdrawn`
    """
    from src.modules.competition.application.dto.enrollment_dto import (
        RemoveEnrolledPlayerRequestDTO,
    )
    from src.modules.competition.application.use_cases.remove_enrolled_player_use_case import (
        RemoveEnrolledPlayerUseCase,
    )
    from tests.unit.modules.competition.application.use_cases.test_avisos_de_actividad import (
        _Registro,
    )

    e = await _escena()
    a_su_cuenta = Invitation.create(
        id=InvitationId.generate(),
        competition_id=e.comp_id,
        inviter_id=e.organizador,
        invitee_email=str(e.invitada.email),
        invitee_user_id=e.invitada.id,
    )
    async with e.uow:
        await e.uow.invitations.add(a_su_cuenta)
    inscripcion = await create_approved_enrollment(e.uow, e.comp_id.value, e.invitada.id)
    a_su_cuenta = Invitation.create(
        id=InvitationId.generate(),
        competition_id=e.comp_id,
        inviter_id=e.organizador,
        invitee_email=str(e.invitada.email),
        invitee_user_id=e.invitada.id,
    )
    async with e.uow:
        await e.uow.invitations.add(a_su_cuenta)
    buzon, registro = Buzon(e.uow), _Registro()

    await RemoveEnrolledPlayerUseCase(
        e.uow, actividad=registro, usuarios=_Usuarios(e), buzon=buzon
    ).execute(RemoveEnrolledPlayerRequestDTO(enrollment_id=inscripcion.id.value), e.organizador)

    assert buzon.una_dentro == {e.invitada.id}
    assert ("invitation_withdrawn", a_su_cuenta.id, e.invitada.id) in registro.avisos


async def test_v25_rechazar_avisa_de_su_invitacion_retirada():
    """
    Given la invitada con su solicitud y una invitación a su cuenta (ADR-066)
    When el organizador la rechaza
    Then `invitation_withdrawn` de esa invitación, como al retirarla él
    """
    from tests.unit.modules.competition.application.use_cases.test_avisos_de_actividad import (
        _Registro,
    )

    e = await _escena()
    solicitud = await _solicitud_de_la_invitada(e)
    a_su_cuenta = Invitation.create(
        id=InvitationId.generate(),
        competition_id=e.comp_id,
        inviter_id=e.organizador,
        invitee_email=str(e.invitada.email),
        invitee_user_id=e.invitada.id,
    )
    async with e.uow:
        await e.uow.invitations.add(a_su_cuenta)
    registro = _Registro()

    await HandleEnrollmentUseCase(e.uow, _Usuarios(e), actividad=registro).execute(
        HandleEnrollmentRequestDTO(enrollment_id=solicitud.id.value, action="REJECT"),
        e.organizador,
    )

    assert ("invitation_withdrawn", a_su_cuenta.id, e.invitada.id) in registro.avisos


async def test_v26_aceptar_una_de_antes_de_quitarla_la_retira_con_numero_y_aviso():
    """
    Given la invitada, con una invitación a su cuenta de ANTES de que el organizador la
          quitara (ADR-066)
    When la acepta
    Then INVITATION_SUPERSEDED; la invitación, retirada; su número encolado dentro; y
         `invitation_withdrawn` (su aviso, si lo tuviera)
    """
    from src.modules.competition.domain.exceptions.competition_violations import (
        InvitationSupersededViolation,
    )
    from src.modules.competition.domain.value_objects.invitation_status import (
        InvitationStatus,
    )
    from tests.unit.modules.competition.application.use_cases.test_avisos_de_actividad import (
        _Registro,
    )

    e = await _escena()
    a_su_cuenta = Invitation.create(
        id=InvitationId.generate(),
        competition_id=e.comp_id,
        inviter_id=e.organizador,
        invitee_email=str(e.invitada.email),
        invitee_user_id=e.invitada.id,
    )
    async with e.uow:
        await e.uow.invitations.add(a_su_cuenta)
    inscripcion = await create_approved_enrollment(e.uow, e.comp_id.value, e.invitada.id)
    async with e.uow:
        suya = await e.uow.enrollments.find_by_id(inscripcion.id)
        suya.quitar_por_el_organizador()
        await e.uow.enrollments.update(suya)
    buzon, registro = Buzon(e.uow), _Registro()

    with pytest.raises(InvitationSupersededViolation):
        await RespondToInvitationUseCase(
            e.uow, e.usuarios, actividad=registro, buzon=buzon
        ).execute(
            RespondInvitationRequestDTO(
                invitation_id=a_su_cuenta.id.value, user_id=e.invitada.id.value, action="ACCEPT"
            )
        )

    async with e.uow:
        invitacion = await e.uow.invitations.find_by_id(a_su_cuenta.id)
    assert invitacion.status is InvitationStatus.CANCELLED
    assert buzon.una_dentro == {e.invitada.id}
    assert registro.avisos == [("invitation_withdrawn", a_su_cuenta.id, e.invitada.id)]


async def test_v27_aceptar_una_de_antes_ya_vencida_da_caducada_no_superada():
    """
    Given la invitada, con una invitación a su cuenta de antes de que la quitaran y ya
          vencida sin pasar a EXPIRED (ADR-066)
    When la acepta
    Then queda EXPIRED, se retira su aviso de invitado (`invitations_closed`) y el error es
         el de caducada (estado), no INVITATION_SUPERSEDED; su número no cambia
    """
    from datetime import timedelta

    from src.modules.competition.domain.exceptions.competition_violations import (
        InvalidInvitationStatusViolation,
        InvitationSupersededViolation,
    )
    from src.modules.competition.domain.value_objects.invitation_status import (
        InvitationStatus,
    )
    from tests.unit.modules.competition.application.use_cases.test_avisos_de_actividad import (
        _Registro,
    )

    e = await _escena()
    vencida = Invitation.create(
        id=InvitationId.generate(),
        competition_id=e.comp_id,
        inviter_id=e.organizador,
        invitee_email=str(e.invitada.email),
        invitee_user_id=e.invitada.id,
    )
    vencida._expires_at = vencida.created_at + timedelta(microseconds=1)
    async with e.uow:
        await e.uow.invitations.add(vencida)
    inscripcion = await create_approved_enrollment(e.uow, e.comp_id.value, e.invitada.id)
    async with e.uow:
        suya = await e.uow.enrollments.find_by_id(inscripcion.id)
        suya.quitar_por_el_organizador()
        await e.uow.enrollments.update(suya)
    buzon, registro = Buzon(e.uow), _Registro()

    with pytest.raises(InvalidInvitationStatusViolation) as error:
        await RespondToInvitationUseCase(
            e.uow, e.usuarios, actividad=registro, buzon=buzon
        ).execute(
            RespondInvitationRequestDTO(
                invitation_id=vencida.id.value, user_id=e.invitada.id.value, action="ACCEPT"
            )
        )

    assert not isinstance(error.value, InvitationSupersededViolation)
    async with e.uow:
        guardada = await e.uow.invitations.find_by_id(vencida.id)
    assert guardada.status is InvitationStatus.EXPIRED
    assert registro.avisos == [("invitations_closed", [(vencida.id, e.invitada.id)])]
    assert buzon.llamadas == []


async def test_v28_aceptar_una_de_antes_a_su_correo_tambien_se_retira():
    """
    Given la invitada, con su invitación solo a su correo verificado, de ANTES de que la
          quitaran (ADR-066)
    When la acepta
    Then INVITATION_SUPERSEDED y la invitación, retirada: por el correo también es suya
    """
    from src.modules.competition.domain.exceptions.competition_violations import (
        InvitationSupersededViolation,
    )
    from src.modules.competition.domain.value_objects.invitation_status import (
        InvitationStatus,
    )

    e = await _escena()
    inscripcion = await create_approved_enrollment(e.uow, e.comp_id.value, e.invitada.id)
    async with e.uow:
        suya = await e.uow.enrollments.find_by_id(inscripcion.id)
        suya.quitar_por_el_organizador()
        await e.uow.enrollments.update(suya)

    with pytest.raises(InvitationSupersededViolation):
        await _responde(e, Buzon(e.uow), "ACCEPT")

    async with e.uow:
        invitacion = await e.uow.invitations.find_by_id(e.invitacion.id)
    assert invitacion.status is InvitationStatus.CANCELLED
