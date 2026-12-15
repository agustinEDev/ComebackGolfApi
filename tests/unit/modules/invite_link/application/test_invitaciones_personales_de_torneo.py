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
| T10  | Vista previa: el estado de una personal (sus       | Abierta aunque el grupo esté cerrado;   |
|      | reglas), no el del enlace de grupo                 | cerrada aunque el grupo esté abierto    |
| T11  | Vista previa: la personal se quedó sin plaza, o se | FULL; CLOSED                            |
|      | anuló                                              |                                         |
| T9   | Quien ya juega en el torneo entra con el enlace de | ALREADY_PLAYING, como la vista previa,   |
|      | otro                                               | sin gastar el enlace                     |
| T8   | Juan vuelve a abrir su propio enlace, ya dentro    | Vista previa OPEN y entrar, `already_in` |
|      | (y si ya no está inscrito)                         | (USED y ALREADY_USED)                    |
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


async def test_get_link_pending_personal_invitation_personal_link(escena):
    """
    T1. Given una invitación personal pendiente
    When: el organizador pide su enlace (y el de una que no hay)
    Then: uno personal; el de la que no hay, 404
    """
    torneo, enlace, invitacion = await _personal(escena)

    assert (enlace.personal_for, enlace.target_id) == (invitacion, torneo)
    with pytest.raises(InviteLinkNotFoundError):
        await escena.mio(torneo, kind=COMP, hueco=uuid4())


async def test_join_personal_claims_then_spends_link(escena):
    """
    T2. Given el enlace personal de una invitación
    When: Juan entra
    Then: se ocupa su invitación, el enlace se gasta DESPUÉS de aceptarla y el aviso lleva el nombre
    """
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


async def test_join_taken_by_other_already_used(escena):
    """
    T3. Given una invitación atada ya a otro
    When: alguien entra con su enlace
    Then: ALREADY_USED, sin gastar el enlace
    """
    _, enlace, _ = await _personal(escena)
    escena.destinos.hueco_no_disponible = MotivoDelHueco.SLOT_TAKEN

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, UserId.generate())

    assert error.value.reason is MotivoNoDisponible.ALREADY_USED
    assert (await _guardado(escena, enlace)).used_at is None


async def test_join_with_tee_raises(escena):
    """
    T4. Given el enlace personal de una invitación de torneo
    When: se entra con una barra
    Then: BarraSoloConElPersonalError
    """
    _, enlace, _ = await _personal(escena)

    with pytest.raises(BarraSoloConElPersonalError):
        await escena.entrar(enlace.token, UserId.generate(), ("WHITE", "MALE"))

    assert escena.destinos.reclamados == []


async def test_preview_tournament_personal_open_or_full(escena):
    """
    T5. Given el enlace personal de una invitación de torneo
    When: se ve la vista previa, abierto y lleno
    Then: OPEN, personal y sin barra; lleno, FULL
    """
    torneo, enlace, _ = await _personal(escena)

    abierta = await escena.ver(enlace.token)
    escena.destinos.fichas[torneo] = replace(
        escena.destinos.fichas[torneo], state=EstadoDeLaEntrada.FULL
    )
    llena = await escena.ver(enlace.token)

    assert (abierta.state, abierta.personal, abierta.tee_color) == ("OPEN", True, None)
    assert abierta.target_name == "Copa de Invierno"
    assert llena.state == "FULL"


async def test_join_profile_fails_link_unspent(escena):
    """
    T6. Given aceptarla falla por el perfil
    When: se entra con el enlace
    Then: el enlace sigue sin gastar
    """
    _, enlace, _ = await _personal(escena)

    async def le_falta_el_genero():
        raise PerfilIncompletoParaEntrarError("GENDER_REQUIRED")

    escena.destinos.al_reclamar = le_falta_el_genero

    with pytest.raises(PerfilIncompletoParaEntrarError):
        await escena.entrar(enlace.token, UserId.generate())

    assert (await _guardado(escena, enlace)).used_at is None


async def test_preview_bound_to_other_used(escena):
    """
    T7. Given una invitación atada a Juan, aún sin aceptar
    When: la ven Bea, Juan y alguien sin sesión
    Then: a Bea, USED (nada más); a Juan y sin sesión, OPEN
    """
    juan, bea = UserId.generate(), UserId.generate()
    invitacion = uuid4()
    torneo = escena.destinos.alta(huecos=[HuecoReservado(invitacion, taken_by=juan)])
    enlace = await escena.mio(torneo, kind=COMP, hueco=invitacion)

    de_bea = await escena.ver(enlace.token, bea)
    de_juan = await escena.ver(enlace.token, juan)
    sin_sesion = await escena.ver(enlace.token)

    assert (de_bea.state, de_bea.inviter_name, de_bea.target_name) == ("USED", None, None)
    assert (de_juan.state, sin_sesion.state) == ("OPEN", "OPEN")


async def test_reopen_own_link_still_enrolled_already_in(escena):
    """
    T8. Given Juan, que entró con su enlace personal de torneo y sigue inscrito
    When: vuelve a abrirlo y a entrar
    Then: la vista previa, OPEN («ya estás dentro»), y entrar, `already_in`; si ya no
          está inscrito, USED y ALREADY_USED
    """
    _, enlace, _ = await _personal(escena)
    juan = UserId.generate()
    await escena.entrar(enlace.token, juan)

    vista = await escena.ver(enlace.token, juan)
    otra_vez = await escena.entrar(enlace.token, juan)
    escena.destinos.dentro.discard(juan)
    fuera = await escena.ver(enlace.token, juan)
    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, juan)

    assert vista.state == "OPEN"
    assert otra_vez.already_in is True
    assert fuera.state == "USED"
    assert error.value.reason is MotivoNoDisponible.ALREADY_USED


async def test_join_already_playing_same_as_preview(escena):
    """
    T9. Given Bea, que ya juega en el torneo
    When: abre y entra con el enlace personal de la invitación de Juan
    Then: la vista previa y entrar dicen lo mismo, ALREADY_PLAYING, sin gastar el enlace
    """
    _, enlace, _ = await _personal(escena)
    bea = UserId.generate()
    escena.destinos.dentro.add(bea)
    escena.destinos.hueco_no_disponible = MotivoDelHueco.ALREADY_PLAYING

    vista = await escena.ver(enlace.token, bea)
    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, bea)

    assert vista.state == "ALREADY_PLAYING"
    assert error.value.reason is MotivoNoDisponible.ALREADY_PLAYING
    assert (await _guardado(escena, enlace)).used_at is None


@pytest.mark.parametrize(
    ("grupo", "personal", "esperado"),
    [
        (EstadoDeLaEntrada.CLOSED, EstadoDeLaEntrada.OPEN, "OPEN"),
        (EstadoDeLaEntrada.OPEN, EstadoDeLaEntrada.CLOSED, "CLOSED"),
        (EstadoDeLaEntrada.OPEN, EstadoDeLaEntrada.FULL, "FULL"),
    ],
)
async def test_preview_personal_state_by_invitation_rules(escena, grupo, personal, esperado):
    """
    T10. Given un torneo cuyo enlace de grupo dice una cosa y una invitación personal otra
         (equipos que se deshacen al aceptarla, draft abierto, sin plazas)
    When: se ve la vista previa del enlace personal
    Then: dice lo de la invitación personal
    """
    torneo, enlace, _ = await _personal(escena)
    escena.destinos.fichas[torneo] = replace(
        escena.destinos.fichas[torneo], state=grupo, personal_state=personal
    )

    vista = await escena.ver(enlace.token)

    assert vista.state == esperado


@pytest.mark.parametrize(("sin_plaza", "esperado"), [(True, "FULL"), (False, "CLOSED")])
async def test_preview_personal_no_room_full_cancelled_closed(escena, sin_plaza, esperado):
    """
    T11. Given el enlace de una invitación personal que ya no es un sitio: se quedó sin plaza
         (o se anuló o caducó)
    When: se ve su vista previa
    Then: FULL (o CLOSED)
    """
    torneo, enlace, invitacion = await _personal(escena)
    escena.destinos.fichas[torneo] = replace(
        escena.destinos.fichas[torneo],
        reserved_slots=(),
        full_slots=frozenset({invitacion}) if sin_plaza else frozenset(),
    )

    vista = await escena.ver(enlace.token)

    assert vista.state == esperado
