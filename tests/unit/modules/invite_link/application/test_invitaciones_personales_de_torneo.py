"""
El enlace personal de una invitación de torneo (ADR-067): el de un sitio, como el de un
hueco, pero el sitio es su invitación.

| Caso | Situación                                          | Resultado                                |
|------|----------------------------------------------------|------------------------------------------|
| T1   | El organizador pide el de una personal pendiente   | Uno personal; con ninguna, 404           |
| T2   | Juan entra                                         | Se ocupa su invitación; el enlace se     |
|      |                                                    | gasta DESPUÉS de aceptarla; aviso con el |
|      |                                                    | nombre                                   |
| T3   | Atada ya a otro                                    | ALREADY_USED, sin gastar el enlace       |
| T4   | Con una barra                                      | BarraSoloConElPersonalError              |
| T5   | Vista previa                                       | OPEN, personal, sin barra; el torneo     |
|      |                                                    | lleno o cerrado lo dice                  |
| T6   | Si aceptarla falla (perfil)                        | El enlace sigue sin gastar               |
| T7   | Atada a otra cuenta, aún sin aceptar               | Con sesión de otro, USED (nada más); de  |
|      |                                                    | quien la tiene o sin sesión, OPEN        |
"""

from dataclasses import replace
from uuid import uuid4

import pytest

from src.modules.invite_link.application.exceptions import (
    BarraSoloConElPersonalError,
    InviteLinkNotAvailableError,
    InviteLinkNotFoundError,
    MotivoNoDisponible,
)
from src.modules.invite_link.application.ports.destinos_port import (
    HuecoReservado,
    PerfilIncompletoParaEntrarError,
)
from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada
from src.shared.domain.value_objects.motivo_del_hueco import MotivoDelHueco
from tests.unit.modules.invite_link.application.test_invite_link_use_cases import COMP, _Escena

pytestmark = pytest.mark.asyncio


@pytest.fixture
def escena():
    return _Escena()


async def _personal(escena):
    invitacion = uuid4()
    torneo = escena.destinos.alta(huecos=[HuecoReservado(invitacion)])
    enlace = await escena.mio(torneo, kind=COMP, hueco=invitacion)
    return torneo, enlace, invitacion


async def _guardado(escena, enlace):
    return await escena.uow.invite_links.find_by_id(InviteLinkId(enlace.id))


async def test_the_organiser_gets_the_link_of_a_pending_personal_invitation(escena):
    """T1"""
    torneo, enlace, invitacion = await _personal(escena)

    assert (enlace.personal_for, enlace.target_id) == (invitacion, torneo)
    with pytest.raises(InviteLinkNotFoundError):
        await escena.mio(torneo, kind=COMP, hueco=uuid4())


async def test_entering_claims_the_invitation_and_spends_the_link_after(escena):
    """T2"""
    torneo, enlace, invitacion = await _personal(escena)
    juan = UserId.generate()
    al_ocupar = []

    async def mira_el_enlace():
        al_ocupar.append((await _guardado(escena, enlace)).used_by)

    escena.destinos.al_reclamar = mira_el_enlace

    respuesta = await escena.entrar(enlace.token, juan)

    assert respuesta.already_in is False
    assert escena.destinos.reclamados == [(COMP, torneo, juan, enlace.id, invitacion)]
    assert al_ocupar == [None]
    assert (await _guardado(escena, enlace)).used_by == juan
    assert escena.aviso.huecos == ["Juan Pérez"]


async def test_an_invitation_taken_by_someone_else_is_already_used(escena):
    """T3"""
    _, enlace, _ = await _personal(escena)
    escena.destinos.hueco_no_disponible = MotivoDelHueco.SLOT_TAKEN

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, UserId.generate())

    assert error.value.reason is MotivoNoDisponible.ALREADY_USED
    assert (await _guardado(escena, enlace)).used_at is None


async def test_a_tee_with_a_tournament_personal_link_is_refused(escena):
    """T4"""
    _, enlace, _ = await _personal(escena)

    with pytest.raises(BarraSoloConElPersonalError):
        await escena.entrar(enlace.token, UserId.generate(), ("WHITE", "MALE"))

    assert escena.destinos.reclamados == []


async def test_the_preview_of_a_tournament_personal_link(escena):
    """T5"""
    torneo, enlace, _ = await _personal(escena)

    abierta = await escena.ver(enlace.token)
    escena.destinos.fichas[torneo] = replace(
        escena.destinos.fichas[torneo], state=EstadoDeLaEntrada.FULL
    )
    llena = await escena.ver(enlace.token)

    assert (abierta.state, abierta.personal, abierta.tee_color) == ("OPEN", True, None)
    assert abierta.target_name == "Copa de Invierno"
    assert llena.state == "FULL"


async def test_a_failed_acceptance_leaves_the_link_unspent(escena):
    """T6"""
    _, enlace, _ = await _personal(escena)

    async def le_falta_el_genero():
        raise PerfilIncompletoParaEntrarError("GENDER_REQUIRED")

    escena.destinos.al_reclamar = le_falta_el_genero

    with pytest.raises(PerfilIncompletoParaEntrarError):
        await escena.entrar(enlace.token, UserId.generate())

    assert (await _guardado(escena, enlace)).used_at is None


async def test_bound_to_someone_else_reads_used_to_others(escena):
    """T7"""
    juan, bea = UserId.generate(), UserId.generate()
    invitacion = uuid4()
    torneo = escena.destinos.alta(huecos=[HuecoReservado(invitacion, taken_by=juan)])
    enlace = await escena.mio(torneo, kind=COMP, hueco=invitacion)

    de_bea = await escena.ver(enlace.token, bea)
    de_juan = await escena.ver(enlace.token, juan)
    sin_sesion = await escena.ver(enlace.token)

    assert (de_bea.state, de_bea.inviter_name, de_bea.target_name) == ("USED", None, None)
    assert (de_juan.state, sin_sesion.state) == ("OPEN", "OPEN")
