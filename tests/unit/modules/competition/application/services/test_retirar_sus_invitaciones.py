"""
Al quitar o rechazar a alguien, sus invitaciones abiertas a ese torneo se retiran (11 dic
2026; ADR-066).

| Caso | Invitación                                             | Queda      |
|------|--------------------------------------------------------|------------|
| R1   | pendiente a su cuenta; a su correo; en espera          | CANCELLED  |
| R2   | de otra persona; suya a otro torneo; ya respondida     | igual      |
| R3   | sin poder leer su cuenta: solo las de su cuenta        |            |
| R4   | con su correo SIN verificar: la del correo se queda    | PENDING    |
| R5   | pendiente ya caducada                                  | EXPIRED    |
"""

from types import SimpleNamespace

import pytest

from src.modules.competition.application.services.retirar_sus_invitaciones import (
    retirar_sus_invitaciones,
)
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.domain.value_objects.user_id import UserId
from tests.unit.modules.competition.application.services.test_quien_ve_la_privada import (
    ORGANIZADOR,
    YO,
    _torneo,
)

pytestmark = pytest.mark.asyncio

OTRO = UserId.generate()


class _Usuarios:
    def __init__(self, verificado=True):
        self.verificado = verificado

    async def find_by_id(self, user_id):
        return SimpleNamespace(
            id=user_id, email=SimpleNamespace(value="yo@test.com"), email_verified=self.verificado
        )


def _invitacion(competicion, correo="yo@test.com", cuenta=YO) -> Invitation:
    return Invitation.create(
        id=InvitationId.generate(),
        competition_id=competicion.id,
        inviter_id=ORGANIZADOR,
        invitee_email=correo,
        invitee_user_id=cuenta,
    )


async def _monta():
    uow = InMemoryUnitOfWork()
    torneo, otro_torneo = await _torneo(uow), await _torneo(uow)
    a_cuenta = _invitacion(torneo)
    a_correo = _invitacion(torneo, cuenta=None)
    en_espera = _invitacion(torneo)
    en_espera.put_on_hold()
    de_otro = _invitacion(torneo, "otro@test.com", OTRO)
    a_otro_torneo = _invitacion(otro_torneo)
    respondida = _invitacion(torneo)
    respondida.decline(respondida_por=YO)
    todas = (a_cuenta, a_correo, en_espera, de_otro, a_otro_torneo, respondida)
    async with uow:
        for invitacion in todas:
            await uow.invitations.add(invitacion)
    inscripcion = Enrollment.request(EnrollmentId.generate(), torneo.id, YO)
    return uow, inscripcion, todas


async def _estados(uow, invitaciones):
    async with uow:
        return [(await uow.invitations.find_by_id(i.id)).status for i in invitaciones]


async def test_open_invitations_to_account_and_email_are_withdrawn_and_nothing_else():
    """R1, R2. Given sus invitaciones y otras / When se le quita / Then solo las suyas abiertas."""
    uow, inscripcion, todas = await _monta()

    async with uow:
        await retirar_sus_invitaciones(uow, _Usuarios(), inscripcion)

    assert await _estados(uow, todas) == [
        InvitationStatus.CANCELLED,
        InvitationStatus.CANCELLED,
        InvitationStatus.CANCELLED,
        InvitationStatus.PENDING,
        InvitationStatus.PENDING,
        InvitationStatus.DECLINED,
    ]


async def test_without_reading_the_account_only_those_to_the_account():
    """R3. Given sin repositorio de usuarios / When se le quita / Then la del correo se queda."""
    uow, inscripcion, todas = await _monta()

    async with uow:
        await retirar_sus_invitaciones(uow, None, inscripcion)

    a_cuenta, a_correo, *_ = await _estados(uow, todas)
    assert (a_cuenta, a_correo) == (InvitationStatus.CANCELLED, InvitationStatus.PENDING)


async def test_with_an_unverified_email_the_one_to_the_email_stays():
    """R4. Given su correo sin verificar (F-07) / When se le quita / Then la del correo, igual."""
    uow, inscripcion, todas = await _monta()

    async with uow:
        retiradas = await retirar_sus_invitaciones(uow, _Usuarios(verificado=False), inscripcion)

    a_cuenta, a_correo, en_espera, *_ = await _estados(uow, todas)
    assert (a_cuenta, a_correo, en_espera) == (
        InvitationStatus.CANCELLED,
        InvitationStatus.PENDING,
        InvitationStatus.CANCELLED,
    )
    # La pendiente le contaba en el número; la en espera, no
    assert [(r.retirada, r.contaba) for r in retiradas] == [(True, True), (True, False)]


async def test_an_expired_pending_one_is_left_expired_not_withdrawn():
    """R5. Given una pendiente que ya venció / When se le quita / Then EXPIRED, caducada ahora."""
    from datetime import timedelta

    uow = InMemoryUnitOfWork()
    torneo = await _torneo(uow)
    vencida = _invitacion(torneo)
    vencida._expires_at = vencida.created_at - timedelta(days=1)
    async with uow:
        await uow.invitations.add(vencida)
        (hecho,) = await retirar_sus_invitaciones(
            uow, None, Enrollment.request(EnrollmentId.generate(), torneo.id, YO)
        )

    assert (hecho.retirada, hecho.caducada_ahora, hecho.contaba) == (False, True, False)
    assert vencida.status is InvitationStatus.EXPIRED
