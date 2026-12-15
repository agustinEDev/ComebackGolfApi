"""
Los enlaces personales de los huecos de una partida rápida (ADR-067, tabla del 14 dic 2026).

| Caso | Situación                                          | Resultado                                |
|------|----------------------------------------------------|------------------------------------------|
| PE1  | El creador pide el enlace de un hueco libre        | Uno personal; pedirlo otra vez, el mismo |
| PE2  | Hueco ocupado, que no es hueco, ajeno o de torneo  | InviteLinkNotFoundError                  |
| PE3  | El enlace de grupo de una partida                  | GroupLinkNotSupportedError               |
| PE4  | Sacar otro del personal                            | El de antes anulado; otro del mismo hueco|
|      |                                                    | (el de otro hueco sigue vivo)            |
| PE5  | Sacar otro de uno de grupo de una partida (viejo)  | GroupLinkNotSupportedError               |
| PE6  | Sacar otro desde uno ya anulado del hueco          | Anula el vivo del hueco; queda uno       |
| PE7  | Sacar otro con el hueco ya no libre                | InviteLinkNotFoundError; ni anula ni     |
|      |                                                    | gasta presupuesto                        |
| PE8  | Quitan el hueco entre la primera lectura y el      | Pedirlo o sacar otro: se relee con el    |
|      | bloqueo del destino                                | destino bloqueado: 404, sin crear nada   |
| PV1  | Vista previa del personal                          | OPEN, personal, con la barra del hueco   |
| PV2  | Vista previa de uno ya usado                       | USED y nada más; a quien lo usó y sigue, |
|      |                                                    | OPEN                                     |
| PV3  | El hueco ya no está libre (quitado, fuera de plazo)| CLOSED                                   |
| PV4  | Quien invita, desactivado                          | CLOSED, sin su nombre ni la barra        |
| PV5  | Con sesión, quien ya juega en la partida (también  | ALREADY_PLAYING                          |
|      | el creador)                                        |                                          |
| PU1  | Entrar con él, cambiando la barra                  | Ocupa SU hueco con esa barra; se gasta;  |
|      |                                                    | aviso con el nombre del hueco            |
| PU2  | Entrar sin barra                                   | Ocupa su hueco con la que tenía          |
| PU3  | Otro entra con uno ya usado                        | ALREADY_USED, sin tocar la partida       |
| PU4  | Quien lo usó vuelve a entrar                       | `already_in`, sin aviso                  |
| PU5  | El hueco ya no libre (quitado) / quien entra ya    | CLOSED / ALREADY_PLAYING; no se gasta    |
|      | juega                                              |                                          |
| PU6  | Una barra que el campo no tiene                    | BarraNoValidaError antes de bloquear el  |
|      |                                                    | enlace; ni se ocupa ni se gasta          |
| PU12 | Al ocupar                                          | El enlace ya va gastado: el commit de    |
|      |                                                    | ocupar se lleva las dos cosas            |
| PU13 | Una barra con el enlace de grupo de un torneo      | BarraSoloConElPersonalError, sin entrar  |
| PU14 | Otra barra con la partida ya empezada              | BarraFijaError antes de bloquear; ni se  |
|      |                                                    | ocupa ni se gasta                        |
| PU15 | Otra barra con un enlace ya gastado                | ALREADY_USED, sin mirar la barra         |
| PU16 | Doble pulsación: al bloquear, ya lo gastó él       | Se relee la partida: dentro, `already_in`|
|      |                                                    | ; si ya no está, ALREADY_USED            |
| PU7  | Creador desactivado, o bloqueo con un jugador      | CLOSED, sin ocupar nada                  |
| PU8  | El creador con su enlace                           | OWN_LINK                                 |
| PU9  | Terminada                                          | Aviso que suena y lo suyo se publica     |
|      |                                                    | después; si publicar falla, ha entrado   |
| PU10 | Uno de grupo de una partida que quedó vivo         | REVOKED                                  |
| PU11 | Uno personal anulado                               | REVOKED                                  |
"""

from datetime import datetime
from uuid import uuid4

import pytest

from src.modules.invite_link.application.exceptions import (
    GroupLinkNotSupportedError,
    InviteLinkNotAvailableError,
    InviteLinkNotFoundError,
    MotivoNoDisponible,
)
from src.modules.invite_link.application.ports.destinos_port import (
    BarraNoValidaError,
    HuecoReservado,
)
from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.motivo_del_hueco import MotivoDelHueco
from tests.unit.modules.invite_link.application.test_invite_link_use_cases import (
    COMP,
    QM,
    _Escena,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
def escena():
    return _Escena()


def _partida(escena, *huecos, editable=True, **mas):
    return escena.destinos.alta(
        instante=datetime(2026, 12, 20, 9),
        huecos=[HuecoReservado(h, "WHITE", "MALE", editable) for h in huecos],
        **mas,
    )


async def _personal(escena, editable=True, **mas):
    hueco = uuid4()
    partida = _partida(escena, hueco, editable=editable, **mas)
    enlace = await escena.mio(partida, kind=QM, hueco=hueco)
    return partida, enlace, hueco


async def test_creator_gets_the_personal_link_of_a_free_slot_once(escena):
    """PE1"""
    partida, enlace, hueco = await _personal(escena)

    otra_vez = await escena.mio(partida, kind=QM, hueco=hueco)

    assert enlace.personal_for == hueco
    assert enlace.target_id == partida
    assert enlace.used_at is None
    assert enlace.url.endswith(f"/i/{enlace.token}")
    assert otra_vez.id == enlace.id


async def test_personal_link_of_no_free_slot_or_of_someone_else_is_not_found(escena):
    """PE2"""
    hueco = uuid4()
    partida = _partida(escena, hueco)
    torneo = escena.destinos.alta()

    for pedido in (
        {"target": partida, "kind": QM, "hueco": uuid4()},
        {"target": partida, "kind": QM, "hueco": hueco, "quien": UserId.generate()},
        {"target": torneo, "kind": COMP, "hueco": hueco},
        {"target": uuid4(), "kind": QM, "hueco": hueco},
    ):
        with pytest.raises(InviteLinkNotFoundError):
            await escena.mio(**pedido)


async def test_group_link_of_a_quick_match_is_not_supported(escena):
    """PE3"""
    partida = _partida(escena, uuid4())

    with pytest.raises(GroupLinkNotSupportedError):
        await escena.mio(partida, kind=QM)


async def test_rotating_a_personal_link_revokes_it_and_keeps_the_slot(escena):
    """PE4"""
    juan, luis = uuid4(), uuid4()
    partida = _partida(escena, juan, luis)
    de_juan = await escena.mio(partida, kind=QM, hueco=juan)
    de_luis = await escena.mio(partida, kind=QM, hueco=luis)

    nuevo = await escena.otro(de_juan.id)

    assert nuevo.id != de_juan.id
    assert nuevo.personal_for == juan
    assert (await escena.ver(de_juan.token)).state == "REVOKED"
    assert (await escena.ver(nuevo.token)).state == "OPEN"
    assert (await escena.ver(de_luis.token)).state == "OPEN"
    # Pedirlo después da el nuevo
    assert (await escena.mio(partida, kind=QM, hueco=juan)).id == nuevo.id


async def test_rotating_an_old_group_link_of_a_quick_match_is_not_supported(escena):
    """PE5"""
    partida = _partida(escena, uuid4())
    viejo = InviteLink.create(QM, partida, escena.creador, datetime(2026, 12, 1))
    await escena.uow.invite_links.add_unless_one_is_live(viejo)

    with pytest.raises(GroupLinkNotSupportedError):
        await escena.otro(viejo.id.value)


async def test_rotating_from_an_old_revoked_one_revokes_the_live_one_of_the_slot(escena):
    """PE6"""
    partida, primero, hueco = await _personal(escena)
    segundo = await escena.otro(primero.id)

    tercero = await escena.otro(primero.id)

    assert (await escena.ver(segundo.token)).state == "REVOKED"
    assert (await escena.ver(tercero.token)).state == "OPEN"
    assert (await escena.mio(partida, kind=QM, hueco=hueco)).id == tercero.id


async def test_rotating_when_the_slot_is_not_free_is_not_found_and_spends_nothing(escena):
    """PE7"""
    from dataclasses import replace

    partida, enlace, _ = await _personal(escena)
    escena.destinos.fichas[partida] = replace(escena.destinos.fichas[partida], reserved_slots=())
    antes = len(escena.uow.invite_links._links)

    with pytest.raises(InviteLinkNotFoundError):
        await escena.otro(enlace.id)

    assert len(escena.uow.invite_links._links) == antes
    assert (await escena.uow.invite_links.find_by_id(enlace_id(enlace))).is_live


async def test_slot_removed_after_the_first_read_is_reread_after_locking(escena):
    """PE8"""
    from dataclasses import replace

    hueco = uuid4()
    partida = _partida(escena, hueco)

    def quitan_el_hueco():
        escena.destinos.fichas[partida] = replace(
            escena.destinos.fichas[partida], reserved_slots=()
        )

    escena.destinos.tras_leer = quitan_el_hueco
    with pytest.raises(InviteLinkNotFoundError):
        await escena.mio(partida, kind=QM, hueco=hueco)
    assert escena.uow.invite_links._links == {}

    escena.destinos.fichas[partida] = replace(
        escena.destinos.fichas[partida], reserved_slots=(HuecoReservado(hueco, "WHITE", "MALE"),)
    )
    enlace = await escena.mio(partida, kind=QM, hueco=hueco)
    escena.destinos.tras_leer = quitan_el_hueco
    with pytest.raises(InviteLinkNotFoundError):
        await escena.otro(enlace.id)
    assert len(escena.uow.invite_links._links) == 1
    assert (await escena.uow.invite_links.find_by_id(enlace_id(enlace))).is_live


async def test_preview_for_someone_already_playing_says_so(escena):
    """PV5"""
    bea = UserId.generate()
    _, enlace, _ = await _personal(escena, jugadores=(escena.creador, bea))

    de_bea = await escena.ver(enlace.token, bea)
    del_creador = await escena.ver(enlace.token, escena.creador)
    de_otro = await escena.ver(enlace.token, UserId.generate())

    assert (de_bea.state, del_creador.state, de_otro.state) == (
        "ALREADY_PLAYING",
        "ALREADY_PLAYING",
        "OPEN",
    )


async def test_preview_with_inactive_creator_is_closed_without_name_nor_tee(escena):
    """PV4"""
    _, enlace, _ = await _personal(escena)
    escena.cuenta.is_active = False

    vista = await escena.ver(enlace.token)

    assert (vista.state, vista.inviter_name) == ("CLOSED", None)
    assert (vista.tee_color, vista.tee_gender) == (None, None)


async def test_preview_of_personal_link_shows_the_slot_tee(escena):
    """PV1"""
    _, enlace, _ = await _personal(escena)

    vista = await escena.ver(enlace.token)

    assert vista.state == "OPEN"
    assert vista.personal is True
    assert (vista.tee_color, vista.tee_gender, vista.tee_editable) == ("WHITE", "MALE", True)
    assert vista.inviter_name == "Agus"
    # Empezada: la barra del hueco, sin poder cambiarla (decisión del dueño)
    _, empezada, _ = await _personal(escena, editable=False)
    fija = await escena.ver(empezada.token)
    assert (fija.state, fija.tee_color, fija.tee_editable) == ("OPEN", "WHITE", False)
    assert vista.course_name == "La Reserva"
    assert vista.free_places is None


async def test_preview_of_used_link_says_used_except_to_who_used_it(escena):
    """PV2"""
    partida, enlace, hueco = await _personal(escena)
    juan = UserId.generate()
    await escena.entrar(enlace.token, juan)
    escena.destinos.fichas[partida] = _con_jugadores(escena, partida, juan)

    usado = await escena.ver(enlace.token)
    assert (await escena.ver(enlace.token, UserId.generate())).state == "USED"
    # Juan está en el hueco: ya no es un hueco libre, y aun así lo ve abierto
    from dataclasses import replace

    escena.destinos.fichas[partida] = replace(escena.destinos.fichas[partida], reserved_slots=())
    assert (await escena.ver(enlace.token, juan)).state == "OPEN"
    # Usado, como anulado: nada de la partida ni de quien invita
    assert usado.state == "USED"
    assert usado.model_dump(exclude={"target_kind", "state", "token"}) == {
        "inviter_name": None,
        "target_name": None,
        "date": None,
        "course_name": None,
        "format": None,
        "free_places": None,
        "requires_approval": False,
        "personal": False,
        "tee_color": None,
        "tee_gender": None,
        "tee_editable": False,
    }
    # Si el creador le liberó, ya no está dentro (y el hueco vuelve): usado también para él
    escena.destinos.fichas[partida] = replace(
        _con_jugadores(escena, partida), reserved_slots=(HuecoReservado(hueco, "WHITE", "MALE"),)
    )
    liberado = await escena.ver(enlace.token, juan)
    assert liberado.state == "USED"
    # El hueco vuelve a estar libre, pero un enlace usado no enseña su barra
    assert (liberado.tee_color, liberado.tee_gender) == (None, None)


def _con_jugadores(escena, partida, *jugadores):
    from dataclasses import replace

    return replace(escena.destinos.fichas[partida], players=frozenset({escena.creador, *jugadores}))


async def test_preview_when_the_slot_is_not_free_anymore_is_closed(escena):
    """PV3"""
    from dataclasses import replace

    partida, enlace, _ = await _personal(escena)
    escena.destinos.fichas[partida] = replace(escena.destinos.fichas[partida], reserved_slots=())

    vista = await escena.ver(enlace.token)

    assert vista.state == "CLOSED"
    assert (vista.tee_color, vista.tee_gender) == (None, None)


async def test_join_claims_his_slot_with_the_tee_and_spends_the_link(escena):
    """PU1"""
    partida, enlace, hueco = await _personal(escena)
    juan = UserId.generate()

    respuesta = await escena.entrar(enlace.token, juan, ("YELLOW", "MALE"))

    assert respuesta.already_in is False
    assert respuesta.target_id == partida
    assert escena.destinos.reclamados == [(QM, partida, juan, enlace.id, hueco)]
    assert escena.destinos.barras == [("YELLOW", "MALE")]
    assert escena.destinos.comprobadas == [(hueco, "YELLOW", "MALE")]
    assert escena.destinos.entradas == []
    assert escena.aviso.huecos == ["Juan Pérez"]
    guardado = await escena.uow.invite_links.find_by_id(enlace_id(enlace))
    assert guardado.used_by == juan and guardado.used_at is not None


def enlace_id(enlace):
    from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId

    return InviteLinkId(enlace.id)


async def test_join_without_tee_keeps_the_slot_one(escena):
    """PU2"""
    _, enlace, _ = await _personal(escena)

    await escena.entrar(enlace.token, UserId.generate())

    assert escena.destinos.barras == [(None, None)]
    # Sin barra, no hay nada que mirar en el campo
    assert escena.destinos.comprobadas == []


async def test_someone_else_with_a_used_link_gets_already_used(escena):
    """PU3"""
    _, enlace, _ = await _personal(escena)
    await escena.entrar(enlace.token, UserId.generate())

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, UserId.generate())

    assert error.value.reason is MotivoNoDisponible.ALREADY_USED
    assert len(escena.destinos.reclamados) == 1
    assert len(escena.aviso.avisados) == 1


async def test_who_used_it_joining_again_is_already_in(escena):
    """PU4"""
    partida, enlace, _ = await _personal(escena)
    juan = UserId.generate()
    await escena.entrar(enlace.token, juan)
    escena.destinos.fichas[partida] = _con_jugadores(escena, partida, juan)

    respuesta = await escena.entrar(enlace.token, juan)

    assert respuesta.already_in is True
    assert len(escena.destinos.reclamados) == 1
    assert len(escena.aviso.avisados) == 1
    # Liberado por el creador: ya no está dentro, y el enlace ya no le vale
    escena.destinos.fichas[partida] = _con_jugadores(escena, partida)
    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, juan)
    assert error.value.reason is MotivoNoDisponible.ALREADY_USED


@pytest.mark.parametrize(
    ("motivo", "dice"),
    [
        (MotivoDelHueco.SLOT_TAKEN, MotivoNoDisponible.CLOSED),
        (MotivoDelHueco.ALREADY_PLAYING, MotivoNoDisponible.ALREADY_PLAYING),
    ],
)
async def test_taken_slot_or_player_inside(escena, motivo, dice):
    """PU5"""
    _, enlace, _ = await _personal(escena)
    escena.destinos.hueco_no_disponible = motivo

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, UserId.generate())

    assert error.value.reason is dice
    assert escena.aviso.avisados == []
    assert (await escena.uow.invite_links.find_by_id(enlace_id(enlace))).used_at is None


async def test_a_tee_the_course_does_not_have_is_refused_without_spending(escena):
    """PU6"""
    _, enlace, _ = await _personal(escena)
    escena.destinos.barra_no_valida = True

    with pytest.raises(BarraNoValidaError):
        await escena.entrar(enlace.token, UserId.generate(), ("RED", "FEMALE"))

    assert (await escena.uow.invite_links.find_by_id(enlace_id(enlace))).used_at is None
    assert escena.aviso.avisados == []
    assert escena.destinos.comprobadas == [(enlace.personal_for, "RED", "FEMALE")]
    assert escena.destinos.reclamados == [] and escena.destinos.barras == []


async def test_another_tee_in_a_started_match_is_locked_before_anything(escena):
    """PU14"""
    from src.modules.invite_link.application.ports.destinos_port import BarraFijaError

    _, enlace, _ = await _personal(escena, editable=False)
    escena.destinos.barra_fija = True

    with pytest.raises(BarraFijaError):
        await escena.entrar(enlace.token, UserId.generate(), ("YELLOW", "MALE"))

    assert escena.destinos.reclamados == []
    assert (await escena.uow.invite_links.find_by_id(enlace_id(enlace))).used_at is None


async def test_a_used_link_says_so_before_looking_at_the_tee(escena):
    """PU15"""
    _, enlace, _ = await _personal(escena)
    await escena.entrar(enlace.token, UserId.generate())
    escena.destinos.barra_fija = True

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, UserId.generate(), ("YELLOW", "MALE"))

    assert error.value.reason is MotivoNoDisponible.ALREADY_USED
    assert escena.destinos.comprobadas == []


async def test_the_link_is_already_spent_when_claiming(escena):
    """PU12"""
    _, enlace, _ = await _personal(escena)
    juan = UserId.generate()
    al_ocupar = []

    async def mira_el_enlace():
        guardado = await escena.uow.invite_links.find_by_id(enlace_id(enlace))
        al_ocupar.append(guardado.used_by)

    escena.destinos.al_reclamar = mira_el_enlace

    await escena.entrar(enlace.token, juan)

    assert al_ocupar == [juan]


async def test_a_tee_with_a_tournament_group_link_is_refused(escena):
    """PU13"""
    from src.modules.invite_link.application.exceptions import BarraSoloConElPersonalError

    enlace = await escena.mio(escena.destinos.alta())

    with pytest.raises(BarraSoloConElPersonalError) as error:
        await escena.entrar(enlace.token, UserId.generate(), ("WHITE", "MALE"))

    assert error.value.error_code == "TEE_ONLY_WITH_PERSONAL_LINK"
    assert escena.destinos.entradas == []


async def test_inactive_creator_or_block_with_a_player_is_closed(escena):
    """PU7"""
    bea, juan = UserId.generate(), UserId.generate()
    _, enlace, _ = await _personal(escena, jugadores=(escena.creador, bea))
    escena.cuenta.is_active = False
    with pytest.raises(InviteLinkNotAvailableError) as inactivo:
        await escena.entrar(enlace.token, juan)
    escena.cuenta.is_active = True
    escena.bloqueos.parejas.add(frozenset({bea, juan}))

    with pytest.raises(InviteLinkNotAvailableError) as bloqueado:
        await escena.entrar(enlace.token, juan)

    assert inactivo.value.reason is bloqueado.value.reason is MotivoNoDisponible.CLOSED
    assert escena.destinos.reclamados == []


async def test_creator_with_his_own_personal_link_is_own_link(escena):
    """PU8"""
    _, enlace, _ = await _personal(escena)

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, escena.creador)

    assert error.value.reason is MotivoNoDisponible.OWN_LINK


async def test_finished_match_notifies_and_publishes_after_even_if_it_fails(escena):
    """PU9"""
    partida, enlace, _ = await _personal(escena)
    escena.destinos.terminada = True
    escena.destinos.falla_al_publicar = True
    juan = UserId.generate()

    respuesta = await escena.entrar(enlace.token, juan)

    assert respuesta.already_in is False
    assert escena.destinos.publicadas == [(QM, partida, juan)]
    assert escena.aviso.huecos == ["Juan Pérez"]


async def test_in_play_does_not_publish(escena):
    """PU9: en juego no hay nada que publicar"""
    _, enlace, _ = await _personal(escena)

    await escena.entrar(enlace.token, UserId.generate())

    assert escena.destinos.publicadas == []


async def test_old_group_link_of_a_quick_match_left_live_is_revoked(escena):
    """PU10"""
    partida = _partida(escena, uuid4())
    viejo = InviteLink.create(QM, partida, escena.creador, datetime(2026, 12, 1))
    await escena.uow.invite_links.add_unless_one_is_live(viejo)
    from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId

    token = escena.firma.sign(InviteLinkId(viejo.id.value))

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(token, UserId.generate())

    assert error.value.reason is MotivoNoDisponible.REVOKED
    assert (await escena.ver(token)).state == "REVOKED"
    assert escena.destinos.entradas == [] and escena.destinos.reclamados == []


async def test_revoked_personal_link_is_revoked(escena):
    """PU11"""
    _, enlace, _ = await _personal(escena)
    await escena.anular(enlace.id)

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, UserId.generate())

    assert error.value.reason is MotivoNoDisponible.REVOKED


@pytest.mark.parametrize("sigue_dentro", [True, False])
async def test_a_double_tap_rereads_the_match_under_the_lock(escena, sigue_dentro):
    """PU16"""
    from datetime import datetime as instante

    partida, enlace, _ = await _personal(escena)
    juan = UserId.generate()
    repo = escena.uow.invite_links
    original = repo.find_by_id_for_update

    async def la_otra_pulsacion_ya_entro(link_id):
        gastado = await original(link_id)
        gastado.mark_used(juan, instante(2026, 12, 15))
        if sigue_dentro:
            escena.destinos.fichas[partida] = _con_jugadores(escena, partida, juan)
        return gastado

    repo.find_by_id_for_update = la_otra_pulsacion_ya_entro

    if sigue_dentro:
        respuesta = await escena.entrar(enlace.token, juan)
        assert respuesta.already_in is True
    else:
        with pytest.raises(InviteLinkNotAvailableError) as error:
            await escena.entrar(enlace.token, juan)
        assert error.value.reason is MotivoNoDisponible.ALREADY_USED
    assert escena.destinos.reclamados == []
