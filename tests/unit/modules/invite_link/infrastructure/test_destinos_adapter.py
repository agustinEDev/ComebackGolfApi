"""
El adaptador de destinos traduce lo de cada módulo a lo del puerto (ADR-066).

| Caso | Situación                                          | Resultado                          |
|------|----------------------------------------------------|------------------------------------|
| A1   | Ficha de un torneo                                 | Con el nombre de su primer campo   |
| A2   | Ficha de un destino que no existe                  | None                               |
| A3   | Entrar: lleno o cerrado en el módulo               | DestinoNoDisponibleError           |
| A4   | Entrar sin género / sin hándicap                   | GENDER_REQUIRED / HANDICAP_REQUIRED|
| A5   | Entrar en un destino que ya no existe              | DestinoDesaparecidoError           |
"""

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.invite_link_entry_dto import (
    CompetitionInviteCardDTO,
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
from src.modules.quick_match.application.exceptions import (
    EntradaPorEnlaceNoDisponibleError as PartidaNoDisponibleError,
    QuickMatchNotFoundError,
)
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


def _adaptador(torneo=None, entrar_torneo=None, partida=None, entrar_partida=None):
    class _Repo:
        async def find_by_id(self, _id):
            return SimpleNamespace(name="La Reserva")

    return DestinosDeLosEnlacesAdapter(
        torneo or _Caso(),
        entrar_torneo or _Caso(),
        partida or _Caso(),
        entrar_partida or _Caso(),
        _Campos(golf_courses=_Repo()),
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
        (QM, PartidaNoDisponibleError(EstadoDeLaEntrada.FULL), EstadoDeLaEntrada.FULL),
        (QM, PartidaNoDisponibleError(EstadoDeLaEntrada.CLOSED), EstadoDeLaEntrada.CLOSED),
    ],
)
async def test_join_unavailable_target_raises_with_reason(kind, error, motivo):
    """
    Given: un destino que no deja entrar
    When: se entra
    Then: DestinoNoDisponibleError con el motivo
    """
    clave = "entrar_torneo" if kind is COMP else "entrar_partida"

    with pytest.raises(DestinoNoDisponibleError) as e:
        await _adaptador(**{clave: _Caso(error=error)}).entrar(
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
    Given: una partida que se borró
    When: se entra
    Then: DestinoDesaparecidoError
    """
    with pytest.raises(DestinoDesaparecidoError):
        await _adaptador(entrar_partida=_Caso(error=QuickMatchNotFoundError())).entrar(
            QM, uuid4(), UserId.generate(), uuid4()
        )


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
        free_places=2,
        state=EstadoDeLaEntrada.OPEN,
        player_ids=[ana, bea],
    )

    resultado = await _adaptador(partida=_Caso(ficha)).ficha(QM, uuid4())

    assert resultado.players == frozenset({UserId(ana), UserId(bea)})
