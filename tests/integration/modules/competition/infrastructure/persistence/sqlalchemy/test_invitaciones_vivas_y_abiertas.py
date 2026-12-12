"""
Las consultas de invitaciones de la regla del privado y de quitar o rechazar (ADR-066), en
SQL de verdad.

| Caso | Consulta                       | Qué cuenta                                          |
|------|--------------------------------|-----------------------------------------------------|
| S1   | `competiciones_con_invitacion_ | PENDING sin caducar u ON_HOLD, por cuenta o correo  |
|      | pendiente`, `tiene_invitacion_ | (sin mayúsculas ni espacios); sin las anteriores a  |
|      | viva`                          | una baja suya                                       |
| S2   | `abiertas_de_para_actualizar`  | PENDING u ON_HOLD de esa persona en ese torneo      |
"""

from datetime import datetime, timedelta

import pytest

from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.competition.infrastructure.persistence.sqlalchemy.invitation_repository import (
    SQLAlchemyInvitationRepository,
)
from tests.integration.modules.competition.infrastructure.persistence.sqlalchemy.test_competition_find_by_id_for_update import (
    _competicion_con_campo,
)
from tests.integration.modules.competition.infrastructure.persistence.sqlalchemy.test_match_repository_for_update import (  # noqa: F401
    creator_id,
    golf_course_id,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

AHORA = datetime(2026, 12, 11, 12, 0)
VIVA = AHORA + timedelta(days=3)


async def _invitacion(repo, competicion, quien, *, correo="yo@test.com", estado=None, **kw):
    invitacion = Invitation.reconstruct(
        id=InvitationId.generate(),
        competition_id=competicion.id,
        inviter_id=competicion.creator_id,
        invitee_email=correo,
        invitee_user_id=quien,
        status=estado or InvitationStatus.PENDING,
        expires_at=kw.get("caduca", VIVA),
        created_at=kw.get("creada", AHORA - timedelta(days=2)),
    )
    await repo.add(invitacion)
    return invitacion


async def test_s1_live_invitations_per_tournament_without_superseded_ones(
    db_session,
    creator_id,  # noqa: F811
    golf_course_id,  # noqa: F811
):
    """
    Given invitaciones en varios torneos: dos vivas en uno, una en espera solo al correo,
          una retirada, una caducada, una de otra persona y una viva en un torneo del que
          el organizador le quitó DESPUÉS de mandarla (ADR-066)
    When se piden sus torneos con invitación viva, con su correo en mayúsculas y espacios
    Then el de dos y el de la espera; ni los demás ni el de la baja (tampoco por id)
    """
    from src.modules.competition.domain.entities.enrollment import Enrollment
    from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
    from src.modules.competition.infrastructure.persistence.sqlalchemy.enrollment_repository import (
        SQLAlchemyEnrollmentRepository,
    )

    repo = SQLAlchemyInvitationRepository(db_session)
    dos, espera, retirada, caducada, de_otro, quitado = [
        await _competicion_con_campo(db_session, creator_id, golf_course_id) for _ in range(6)
    ]
    await _invitacion(repo, dos, creator_id, creada=AHORA - timedelta(days=2))
    await _invitacion(repo, dos, creator_id, creada=AHORA - timedelta(hours=1))
    await _invitacion(repo, espera, None, estado=InvitationStatus.ON_HOLD)
    await _invitacion(repo, retirada, creator_id, estado=InvitationStatus.CANCELLED)
    await _invitacion(repo, caducada, creator_id, caduca=AHORA - timedelta(seconds=1))
    await _invitacion(repo, de_otro, None, correo="otro@test.com")
    await _invitacion(repo, quitado, creator_id)
    inscripcion = Enrollment.request(EnrollmentId.generate(), quitado.id, creator_id)
    inscripcion.approve()
    inscripcion.quitar_por_el_organizador()
    await SQLAlchemyEnrollmentRepository(db_session).add(inscripcion)
    await db_session.commit()

    vivas = await repo.competiciones_con_invitacion_pendiente(creator_id, "  Yo@Test.COM ", AHORA)

    assert vivas == {dos.id, espera.id}
    assert await repo.competiciones_con_invitacion_pendiente(creator_id, None, AHORA) == {dos.id}
    assert await repo.tiene_invitacion_viva(creator_id, None, dos.id, AHORA) is True
    assert await repo.tiene_invitacion_viva(creator_id, None, quitado.id, AHORA) is False


async def test_s2_open_ones_of_that_person_in_that_tournament(
    db_session,
    creator_id,  # noqa: F811
    golf_course_id,  # noqa: F811
):
    """
    Given en un torneo: pendiente a su cuenta, en espera a su correo, rechazada y de otra
          persona; y una pendiente suya en otro torneo
    When se piden las abiertas de esa persona en ese torneo, con su correo
    Then la pendiente y la en espera, nada más
    """
    repo = SQLAlchemyInvitationRepository(db_session)
    torneo, otro = [
        await _competicion_con_campo(db_session, creator_id, golf_course_id) for _ in range(2)
    ]
    pendiente = await _invitacion(repo, torneo, creator_id)
    en_espera = await _invitacion(repo, torneo, None, estado=InvitationStatus.ON_HOLD)
    await _invitacion(repo, torneo, creator_id, estado=InvitationStatus.DECLINED)
    await _invitacion(repo, torneo, None, correo="otro@test.com")
    await _invitacion(repo, otro, creator_id)
    await db_session.commit()

    abiertas = await repo.abiertas_de_para_actualizar(creator_id, " YO@test.com", torneo.id)
    sin_correo = await repo.abiertas_de_para_actualizar(creator_id, None, torneo.id)

    assert {i.id for i in abiertas} == {pendiente.id, en_espera.id}
    assert {i.id for i in sin_correo} == {pendiente.id}


async def test_s3_acceptable_ids_leave_out_one_older_than_a_removal(
    db_session,
    creator_id,  # noqa: F811
    golf_course_id,  # noqa: F811
):
    """
    Given dos invitaciones pendientes a su cuenta en torneos distintos, y en uno el
          organizador le quitó DESPUÉS de mandarla (ADR-066)
    When se piden las que aún se pueden aceptar
    Then solo la del otro torneo
    """
    from src.modules.competition.domain.entities.enrollment import Enrollment
    from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
    from src.modules.competition.infrastructure.persistence.sqlalchemy.enrollment_repository import (
        SQLAlchemyEnrollmentRepository,
    )

    repo = SQLAlchemyInvitationRepository(db_session)
    quitado, otro = [
        await _competicion_con_campo(db_session, creator_id, golf_course_id) for _ in range(2)
    ]
    vieja = await _invitacion(repo, quitado, creator_id)
    viva = await _invitacion(repo, otro, creator_id)
    inscripcion = Enrollment.request(EnrollmentId.generate(), quitado.id, creator_id)
    inscripcion.approve()
    inscripcion.quitar_por_el_organizador()
    await SQLAlchemyEnrollmentRepository(db_session).add(inscripcion)
    await db_session.commit()

    assert await repo.find_acceptable_ids([vieja.id, viva.id], AHORA) == {viva.id}
