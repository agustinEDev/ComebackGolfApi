"""
El adaptador de destinos traduce lo de cada módulo a lo del puerto (ADR-066).

| Caso | Situación                                          | Resultado                          |
|------|----------------------------------------------------|------------------------------------|
| A1   | Ficha de un torneo                                 | Con el nombre de su primer campo   |
| A2   | Ficha de un destino que no existe                  | None                               |
| A3   | Entrar: lleno o cerrado en el módulo               | DestinoNoDisponibleError           |
| A4   | Entrar sin género / sin hándicap                   | GENDER_REQUIRED / HANDICAP_REQUIRED|
| A5   | Entrar en un destino que ya no existe              | DestinoDesaparecidoError           |
| A7   | Ocupar con otra barra que el campo no tiene        | BarraNoValidaError (ADR-067)       |
| A8   | Ficha de una partida con huecos                    | Cada hueco con su barra            |
| A12  | Ocupar en un torneo                                | Su invitación personal: atada a    |
|      |                                                    | otro, SLOT_TAKEN; ya juega,        |
|      |                                                    | ALREADY_PLAYING; FULL, CLOSED y el |
|      |                                                    | perfil, tal cual                   |
| A13  | Ficha de un torneo con personales                  | Cada una, un sitio                 |
| A15  | Ficha de un torneo: el estado de una personal y las| Tal cual, en `personal_state` y     |
|      | personales sin plaza                               | `full_slots`                       |
| A14  | Ficha de un torneo que mira alguien ya inscrito    | Él, en sus jugadores; si no, nadie |
| A9   | Mirar la barra antes de entrar                     | Su caso de uso; la que no hay,     |
|      |                                                    | BarraNoValidaError; empezada,      |
|      |                                                    | BarraFijaError; torneo, nada       |
| A10  | Ocupar con otra barra en una empezada              | BarraFijaError                     |
"""

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.invite_link_entry_dto import (
    CompetitionInviteCardDTO,
    JoinCompetitionByLinkResponseDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    EntradaPorEnlaceNoDisponibleError as TorneoNoDisponibleError,
)
from src.modules.competition.application.services.genero_obligatorio import GenderRequiredError
from src.modules.competition.application.services.handicap_obligatorio import (
    HandicapRequiredError,
)
from src.modules.invite_link.application.ports.destinos_port import (
    DestinoDesaparecidoError,
    DestinoNoDisponibleError,
    PerfilIncompletoParaEntrarError,
)
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.invite_link.infrastructure.adapters.destinos_adapter import (
    DestinosDeLosEnlacesAdapter,
)
from src.modules.quick_match.application.exceptions import QuickMatchNotFoundError
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada

pytestmark = pytest.mark.asyncio

COMP, QM = InviteTargetKind.COMPETITION, InviteTargetKind.QUICK_MATCH


class _Caso:
    def __init__(self, resultado=None, error=None):
        self.resultado, self.error = resultado, error

    async def execute(self, _request):
        if self.error is not None:
            raise self.error
        return self.resultado


class _Campos(SimpleNamespace):
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None


def _adaptador(
    torneo=None,
    entrar_torneo=None,
    partida=None,
    ocupar=None,
    publicar=None,
    aprobar=None,
    comprobar=None,
    ocupar_invitacion=None,
):
    class _Repo:
        async def find_by_id(self, _id):
            return SimpleNamespace(name="La Reserva")

    return DestinosDeLosEnlacesAdapter(
        torneo or _Caso(),
        entrar_torneo or _Caso(),
        partida or _Caso(),
        _Campos(golf_courses=_Repo()),
        ocupar or _Caso(),
        publicar or _Caso(),
        aprobar or _Caso(),
        comprobar or _Caso(),
        ocupar_invitacion or _Caso(),
    )


async def test_card_of_tournament_has_first_course_name():
    """
    Given: un torneo con su primer campo
    When: se pide su ficha
    Then: con el nombre del campo y su estado
    """
    creador = uuid4()
    ficha = CompetitionInviteCardDTO(
        creator_id=creador,
        name="Copa",
        start_date=date(2026, 12, 20),
        golf_course_id=uuid4(),
        tournament_type="MEDAL",
        free_places=3,
        state="OPEN",
        is_private=True,
    )

    resultado = await _adaptador(torneo=_Caso(ficha)).ficha(COMP, uuid4())

    assert resultado.course_name == "La Reserva"
    assert resultado.creator_id == UserId(creador)
    assert resultado.state is EstadoDeLaEntrada.OPEN


@pytest.mark.parametrize(
    ("kind", "caso"),
    [(COMP, "torneo"), (QM, "partida")],
)
async def test_card_of_missing_target_is_none(kind, caso):
    """
    Given: un destino que no existe
    When: se pide su ficha
    Then: None
    """
    error = CompetitionNotFoundError() if kind is COMP else QuickMatchNotFoundError()

    assert await _adaptador(**{caso: _Caso(error=error)}).ficha(kind, uuid4()) is None


@pytest.mark.parametrize(
    ("kind", "error", "motivo"),
    [
        (COMP, TorneoNoDisponibleError(EstadoDeLaEntrada.FULL), EstadoDeLaEntrada.FULL),
        (COMP, TorneoNoDisponibleError(EstadoDeLaEntrada.CLOSED), EstadoDeLaEntrada.CLOSED),
    ],
)
async def test_join_unavailable_target_raises_with_reason(kind, error, motivo):
    """
    Given: un destino que no deja entrar
    When: se entra
    Then: DestinoNoDisponibleError con el motivo
    """
    with pytest.raises(DestinoNoDisponibleError) as e:
        await _adaptador(entrar_torneo=_Caso(error=error)).entrar(
            kind, uuid4(), UserId.generate(), uuid4()
        )

    assert e.value.motivo is motivo


@pytest.mark.parametrize(
    ("error", "codigo"),
    [
        (GenderRequiredError("x"), "GENDER_REQUIRED"),
        (HandicapRequiredError("x"), "HANDICAP_REQUIRED"),
    ],
)
async def test_join_with_incomplete_profile_raises_its_code(error, codigo):
    """
    Given: a quien le falta el género o el hándicap
    When: entra en un torneo
    Then: PerfilIncompletoParaEntrarError con su código
    """
    with pytest.raises(PerfilIncompletoParaEntrarError) as e:
        await _adaptador(entrar_torneo=_Caso(error=error)).entrar(
            COMP, uuid4(), UserId.generate(), uuid4()
        )

    assert e.value.error_code == codigo


async def test_join_missing_target_raises_gone():
    """
    Given: un torneo que se borró
    When: se entra
    Then: DestinoDesaparecidoError
    """
    with pytest.raises(DestinoDesaparecidoError):
        await _adaptador(entrar_torneo=_Caso(error=CompetitionNotFoundError())).entrar(
            COMP, uuid4(), UserId.generate(), uuid4()
        )


async def test_claim_with_a_tee_the_course_does_not_have_is_invalid_tee():
    """A7"""
    from src.modules.invite_link.application.ports.destinos_port import BarraNoValidaError
    from src.modules.quick_match.application.exceptions import InvalidTeeSelectionError

    ocupar = _Caso(error=InvalidTeeSelectionError("RED is not a valid tee"))

    with pytest.raises(BarraNoValidaError) as e:
        await _adaptador(ocupar=ocupar).reclamar(
            QM, uuid4(), UserId(uuid4()), uuid4(), uuid4(), tee_color="RED", tee_gender="FEMALE"
        )

    assert e.value.error_code == "INVALID_TEE"


async def test_claim_with_another_tee_in_a_started_match_is_locked():
    """A10"""
    from src.modules.invite_link.application.ports.destinos_port import BarraFijaError
    from src.modules.quick_match.application.exceptions import TeeLockedError

    with pytest.raises(BarraFijaError):
        await _adaptador(ocupar=_Caso(error=TeeLockedError("empezada"))).reclamar(
            QM, uuid4(), UserId(uuid4()), uuid4(), uuid4(), tee_color="RED", tee_gender="FEMALE"
        )


async def test_card_of_quick_match_gives_each_slot_its_tee():
    """A8"""
    from datetime import datetime

    from src.modules.invite_link.application.ports.destinos_port import HuecoReservado
    from src.modules.quick_match.application.dto.quick_match_dto import (
        QuickMatchInviteCardDTO,
        ReservedSlotDTO,
    )

    hueco = uuid4()
    ficha = QuickMatchInviteCardDTO(
        creator_id=uuid4(),
        played_at=datetime(2026, 12, 20, 9, 0),
        golf_course_id=uuid4(),
        format="STABLEFORD",
        reserved_slots=[
            ReservedSlotDTO(
                participant_id=hueco, tee_color="WHITE", tee_gender="MALE", tee_editable=True
            )
        ],
    )

    resultado = await _adaptador(partida=_Caso(ficha)).ficha(QM, uuid4())

    assert resultado.reserved_slots == (HuecoReservado(hueco, "WHITE", "MALE", True),)
    assert resultado.hueco(hueco) == HuecoReservado(hueco, "WHITE", "MALE", True)
    assert resultado.hueco(uuid4()) is None
    # Una partida no tiene plazas por enlace: solo sus huecos
    assert (resultado.free_places, resultado.state) == (None, EstadoDeLaEntrada.CLOSED)


async def test_card_of_quick_match_carries_its_players():
    """
    Given: una partida con dos jugadores con cuenta
    When: se pide su ficha
    Then: lleva a esos jugadores (para mirar los bloqueos con todos, B1)
    """
    from datetime import datetime

    from src.modules.quick_match.application.dto.quick_match_dto import QuickMatchInviteCardDTO

    ana, bea = uuid4(), uuid4()
    ficha = QuickMatchInviteCardDTO(
        creator_id=ana,
        name=None,
        played_at=datetime(2026, 12, 20, 9, 0),
        golf_course_id=uuid4(),
        format="STABLEFORD",
        player_ids=[ana, bea],
    )

    resultado = await _adaptador(partida=_Caso(ficha)).ficha(QM, uuid4())

    assert resultado.players == frozenset({UserId(ana), UserId(bea)})


@pytest.mark.parametrize(
    ("error", "esperado"),
    [
        ("TAKEN", "SLOT_TAKEN"),
        ("ALREADY_PLAYING", "ALREADY_PLAYING"),
        ("FULL", "FULL"),
        ("CLOSED", "CLOSED"),
        ("genero", "GENDER_REQUIRED"),
        ("handicap", "HANDICAP_REQUIRED"),
    ],
)
async def test_claim_in_a_tournament_goes_to_its_personal_invitation(error, esperado):
    """A12: el sitio de un torneo es su invitación personal (ADR-067)."""
    from src.modules.competition.application.exceptions import (
        InvitacionPersonalNoDisponibleError,
        MotivoDeLaInvitacionPersonal,
    )
    from src.modules.invite_link.application.ports.destinos_port import (
        HuecoNoDisponibleError,
    )

    errores = {
        "TAKEN": InvitacionPersonalNoDisponibleError(MotivoDeLaInvitacionPersonal.TAKEN),
        "ALREADY_PLAYING": InvitacionPersonalNoDisponibleError(
            MotivoDeLaInvitacionPersonal.ALREADY_PLAYING
        ),
        "FULL": InvitacionPersonalNoDisponibleError(MotivoDeLaInvitacionPersonal.FULL),
        "CLOSED": InvitacionPersonalNoDisponibleError(MotivoDeLaInvitacionPersonal.CLOSED),
        "genero": GenderRequiredError("x"),
        "handicap": HandicapRequiredError("x"),
    }

    with pytest.raises(
        (HuecoNoDisponibleError, DestinoNoDisponibleError, PerfilIncompletoParaEntrarError)
    ) as capturado:
        await _adaptador(ocupar_invitacion=_Caso(error=errores[error])).reclamar(
            COMP, uuid4(), UserId(uuid4()), uuid4(), uuid4()
        )

    e = capturado.value
    dicho = e.error_code if isinstance(e, PerfilIncompletoParaEntrarError) else e.motivo.value
    assert dicho == esperado


async def test_claim_in_a_tournament_enters_with_the_invitee_name():
    """A12: entra, con el nombre que puso el organizador (para el aviso)."""
    from src.modules.competition.application.dto.invitation_dto import (
        ClaimPersonalInvitationResponseDTO,
    )

    class _Apunta(_Caso):
        def __init__(self):
            super().__init__(
                ClaimPersonalInvitationResponseDTO(already_in=False, invitee_name="Juan")
            )
            self.pedidos: list = []

        async def execute(self, request):
            self.pedidos.append(request)
            return self.resultado

    ocupar = _Apunta()
    torneo, juan, invitacion = uuid4(), UserId(uuid4()), uuid4()

    entrada = await _adaptador(ocupar_invitacion=ocupar).reclamar(
        COMP, torneo, juan, uuid4(), invitacion
    )

    assert (entrada.already_in, entrada.slot_name) == (False, "Juan")
    pedido = ocupar.pedidos[0]
    assert (pedido.competition_id, pedido.invitation_id, pedido.user_id) == (
        torneo,
        invitacion,
        juan.value,
    )


@pytest.mark.parametrize(
    ("error", "esperado"),
    [
        ("hueco", "SLOT_TAKEN"),
        ("perfil", "HANDICAP_REQUIRED"),
        ("cerrada", "CLOSED"),
        ("no_existe", "GONE"),
    ],
)
async def test_claim_translates_each_error_of_the_match(error, esperado):
    """Cada error de ocupar, al del puerto (ADR-066)."""
    from src.modules.invite_link.application.ports.destinos_port import (
        DestinoDesaparecidoError,
        DestinoNoDisponibleError,
        HuecoNoDisponibleError,
        PerfilIncompletoParaEntrarError,
    )
    from src.modules.quick_match.application.exceptions import (
        EntradaPorEnlaceNoDisponibleError,
        HuecoReservadoNoDisponibleError,
        PerfilIncompletoParaOcuparError,
        QuickMatchNotFoundError,
    )
    from src.shared.domain.value_objects.motivo_del_hueco import MotivoDelHueco

    errores = {
        "hueco": HuecoReservadoNoDisponibleError(MotivoDelHueco.SLOT_TAKEN),
        "perfil": PerfilIncompletoParaOcuparError("HANDICAP_REQUIRED"),
        "cerrada": EntradaPorEnlaceNoDisponibleError(EstadoDeLaEntrada.CLOSED),
        "no_existe": QuickMatchNotFoundError("x"),
    }
    adaptador = _adaptador(ocupar=_Caso(error=errores[error]))

    with pytest.raises(
        (
            HuecoNoDisponibleError,
            PerfilIncompletoParaEntrarError,
            DestinoNoDisponibleError,
            DestinoDesaparecidoError,
        )
    ) as capturado:
        await adaptador.reclamar(QM, uuid4(), UserId(uuid4()), uuid4(), uuid4())

    dicho = {
        HuecoNoDisponibleError: lambda e: e.motivo.value,
        PerfilIncompletoParaEntrarError: lambda e: e.error_code,
        DestinoNoDisponibleError: lambda e: e.motivo.value,
        DestinoDesaparecidoError: lambda e: "GONE",
    }[type(capturado.value)](capturado.value)
    assert dicho == esperado


async def test_claim_and_publish_reach_the_match_use_cases():
    """Ocupar devuelve lo de la partida; publicar le pasa la partida y quien ocupó."""
    from src.modules.quick_match.application.dto.quick_match_dto import (
        ClaimReservedSlotResponseDTO,
    )

    class _Apunta(_Caso):
        def __init__(self, resultado=None):
            super().__init__(resultado)
            self.pedidos: list = []

        async def execute(self, request):
            self.pedidos.append(request)
            return self.resultado

    ocupar = _Apunta(
        ClaimReservedSlotResponseDTO(already_in=False, slot_name="Juan", finished=True)
    )
    publicar = _Apunta()
    adaptador = _adaptador(ocupar=ocupar, publicar=publicar)
    partida, juan, hueco = uuid4(), UserId(uuid4()), uuid4()

    entrada = await adaptador.reclamar(
        QM, partida, juan, uuid4(), hueco, tee_color="YELLOW", tee_gender="MALE"
    )
    await adaptador.publica_lo_ocupado(QM, partida, juan)

    assert (entrada.already_in, entrada.slot_name, entrada.finished) == (False, "Juan", True)
    assert ocupar.pedidos[0].participant_id == hueco
    assert (ocupar.pedidos[0].tee_color, ocupar.pedidos[0].tee_gender) == ("YELLOW", "MALE")
    assert (publicar.pedidos[0].quick_match_id, publicar.pedidos[0].user_id) == (
        partida,
        juan.value,
    )


ENTRAN = (uuid4(), uuid4())


class _Apunta(_Caso):
    def __init__(self):
        super().__init__()
        self.pedidos: list = []

    async def execute(self, request):
        self.pedidos.append(request)
        return SimpleNamespace(user_ids=list(ENTRAN))


async def test_approve_requests_goes_to_the_tournament_only():
    """
    Given: el organizador apaga la aprobación de un enlace
    When: se piden las solicitudes de un torneo y de una partida
    Then: el torneo con su id, el organizador y el enlace, y dice quiénes entraron; la
          partida, nada y nadie (no pide aprobar)
    """
    caso = _Apunta()
    adaptador = _adaptador(aprobar=caso)
    torneo, organizador, enlace = uuid4(), UserId(uuid4()), uuid4()

    del_torneo = await adaptador.aprueba_las_solicitudes(COMP, torneo, organizador, enlace)
    de_la_partida = await adaptador.aprueba_las_solicitudes(QM, uuid4(), organizador, enlace)

    assert (del_torneo, de_la_partida) == ([UserId(u) for u in ENTRAN], [])
    assert [(p.competition_id, p.organizer_id, p.invite_link_id) for p in caso.pedidos] == [
        (torneo, organizador.value, enlace)
    ]


@pytest.mark.parametrize("privado", [True, False])
async def test_card_of_tournament_allows_approval_only_if_private(privado):
    """Given un torneo privado o público / When su ficha / Then aprobar solo en el privado."""
    ficha = CompetitionInviteCardDTO(
        creator_id=uuid4(),
        name="Copa",
        start_date=date(2026, 12, 20),
        tournament_type="MEDAL",
        state="OPEN",
        is_private=privado,
    )

    resultado = await _adaptador(torneo=_Caso(ficha)).ficha(COMP, uuid4())

    assert resultado.approval_allowed is privado


@pytest.mark.parametrize("repetida", [True, False])
async def test_join_tournament_passes_on_a_repeated_request(repetida):
    """Given el torneo dice si la solicitud ya la tenía / When entrar / Then se pasa tal cual."""
    respuesta = JoinCompetitionByLinkResponseDTO(
        already_in=False, pending_approval=True, repeated_request=repetida
    )

    entrada = await _adaptador(entrar_torneo=_Caso(respuesta)).entrar(
        COMP, uuid4(), UserId(uuid4()), uuid4(), requires_approval=True
    )

    assert (entrada.already_in, entrada.pending_approval, entrada.repeated_request) == (
        False,
        True,
        repetida,
    )


async def test_checking_the_tee_asks_the_claim_and_translates_its_error():
    """A9"""
    from src.modules.invite_link.application.ports.destinos_port import (
        BarraFijaError,
        BarraNoValidaError,
    )
    from src.modules.quick_match.application.exceptions import (
        InvalidTeeSelectionError,
        TeeLockedError,
    )

    class _Comprobar:
        def __init__(self, error=None):
            self.pedidas: list = []
            self._error = error

        async def execute(self, request):
            self.pedidas.append(request)
            if self._error is not None:
                raise self._error

    partida, hueco = uuid4(), uuid4()
    bien = _Comprobar()
    await _adaptador(comprobar=bien).comprueba_la_barra(QM, partida, hueco, "YELLOW", "MALE")
    mal = _Comprobar(InvalidTeeSelectionError("RED"))
    with pytest.raises(BarraNoValidaError):
        await _adaptador(comprobar=mal).comprueba_la_barra(QM, partida, hueco, "RED", "FEMALE")
    fija = _Comprobar(TeeLockedError("empezada"))
    with pytest.raises(BarraFijaError) as error:
        await _adaptador(comprobar=fija).comprueba_la_barra(QM, partida, hueco, "RED", "FEMALE")
    assert error.value.error_code == "TEE_LOCKED"
    torneo = _Comprobar(AssertionError("no se llama"))
    await _adaptador(comprobar=torneo).comprueba_la_barra(COMP, partida, hueco, "RED", "FEMALE")

    (pedida,) = bien.pedidas
    assert (pedida.quick_match_id, pedida.participant_id) == (partida, hueco)
    assert (pedida.tee_color, pedida.tee_gender) == ("YELLOW", "MALE")
    assert torneo.pedidas == []


async def test_card_of_tournament_with_personal_invitations_one_slot_each():
    """
    A13. Given un torneo con dos invitaciones personales, una atada a Juan
    When: se pide su ficha
    Then: cada una es un sitio, la atada con quién la tiene
    """
    from src.modules.competition.application.dto.invite_link_entry_dto import (
        PersonalInvitationSlotDTO,
    )

    libre, atada, juan = uuid4(), uuid4(), uuid4()
    ficha = CompetitionInviteCardDTO(
        creator_id=uuid4(),
        name="Copa",
        start_date=date(2026, 12, 20),
        tournament_type="MEDAL",
        state="OPEN",
        is_private=True,
        personal_invitations=[
            PersonalInvitationSlotDTO(invitation_id=libre),
            PersonalInvitationSlotDTO(invitation_id=atada, bound_user_id=juan),
        ],
    )

    resultado = await _adaptador(torneo=_Caso(ficha)).ficha(COMP, uuid4())

    assert resultado.hueco(libre).taken_by is None
    assert resultado.hueco(atada).taken_by == UserId(juan)


@pytest.mark.parametrize("inscrito", [True, False])
async def test_card_of_tournament_viewer_enrolled_is_a_player(inscrito):
    """
    A14. Given un torneo que mira Juan, inscrito o no
    When: se pide su ficha
    Then: inscrito, Juan está en sus jugadores (quien usó su enlace personal y sigue); si
          no, no hay nadie
    """
    juan = UserId(uuid4())
    ficha = CompetitionInviteCardDTO(
        creator_id=uuid4(),
        name="Copa",
        start_date=date(2026, 12, 20),
        tournament_type="MEDAL",
        state="OPEN",
        is_private=True,
        viewer_enrolled=inscrito,
    )

    resultado = await _adaptador(torneo=_Caso(ficha)).ficha(COMP, uuid4(), juan)

    assert resultado.players == (frozenset({juan}) if inscrito else frozenset())


async def test_card_of_tournament_carries_personal_state_and_no_room():
    """
    A15. Given un torneo cuyo enlace de grupo está cerrado, pero una personal se aceptaría, y
         una personal sin plaza
    When: se pide su ficha
    Then: lleva el estado de una personal y las sin plaza, aparte
    """
    sin_plaza = uuid4()
    ficha = CompetitionInviteCardDTO(
        creator_id=uuid4(),
        name="Copa",
        start_date=date(2026, 12, 20),
        tournament_type="MEDAL",
        state="CLOSED",
        is_private=True,
        personal_state="OPEN",
        no_room_personal_invitations=[sin_plaza],
    )

    resultado = await _adaptador(torneo=_Caso(ficha)).ficha(COMP, uuid4())

    assert resultado.state is EstadoDeLaEntrada.CLOSED
    assert resultado.personal_state is EstadoDeLaEntrada.OPEN
    assert resultado.full_slots == frozenset({sin_plaza})
