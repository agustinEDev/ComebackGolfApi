"""
Lo que el organizador cambia en las partidas también mueve el número del icono (ADR-063,
decisión del 5 dic 2026): un BADGE sin actor, de una vez y en su misma transacción, para
los jugadores de la partida.

    #   acción                                         | BADGE para
    ----|---------------------------------------------|-------------------------------
    O1  corregir un hoyo                               | los de la partida
    O2  borrar lo anotado en un hoyo                   | los de la partida
    O3  reabrir una tarjeta                            | los de la partida
    O4  marcar no presentado                           | los de la partida (y la franja)
    O5  retirar a un jugador                           | los de la partida
    O6  validar lo anotado de quien juega solo         | los de la partida
    O7  cerrar la franja                               | los de las partidas que cierra
    O8  retirar a un jugador de un fourball            | los cuatro del partido
"""

import pytest

from src.modules.competition.application.dto.partidas_dto import CorrectHoleBodyDTO
from src.modules.competition.application.use_cases.organizador_de_partidas_use_case import (
    BorrarHoyoDePartidaUseCase,
    CerrarFranjaUseCase,
    CorregirHoyoDePartidaUseCase,
    MarcarNoPresentadoUseCase,
    ReabrirTarjetaUseCase,
    RetirarJugadorUseCase,
    ValidarLoAnotadoUseCase,
)
from src.modules.competition.application.use_cases.withdraw_match_player_use_case import (
    WithdrawMatchPlayerUseCase,
)
from src.modules.competition.domain.services.scoring_service import ScoringService
from src.modules.user.domain.value_objects.aviso_push import PushKind
from tests.unit.modules.competition.application.use_cases.test_anotar_hoyo_de_partida_use_case import (
    _partida,
)
from tests.unit.modules.competition.application.use_cases.test_el_marcador_que_se_va_use_cases import (
    _solo_en_juego,
)
from tests.unit.modules.competition.application.use_cases.test_entregar_tarjeta_de_partida_use_case import (
    _en_juego,
)
from tests.unit.modules.competition.application.use_cases.test_fourball_withdrawn_player import (
    CREADOR,
    _Escena,
)

pytestmark = pytest.mark.asyncio


class Buzon:
    def __init__(self):
        self.llamadas = []

    async def encola(self, avisos):
        self.llamadas.append(list(avisos))

    async def traslada_origenes(self, de_a):
        return None


def _una_vez_sin_actor(buzon, jugadores):
    (avisos,) = buzon.llamadas
    assert {a.user_id for a in avisos} >= set(jugadores)
    assert all(a.kind is PushKind.BADGE and a.actor_id is None for a in avisos)


def _con(clase, escenario, buzon):
    return clase(
        uow=escenario.uow, zonas=escenario.zonas, reloj=lambda: escenario.ahora, buzon=buzon
    )


async def test_o1_correcting_a_hole():
    escenario, partida = await _en_juego()
    buzon = Buzon()

    await _con(CorregirHoyoDePartidaUseCase, escenario, buzon).execute(
        partida.id.value,
        partida.user_ids[0].value,
        1,
        CorrectHoleBodyDTO(own_score=4, marker_score=4),
        escenario.creador,
        False,
    )

    _una_vez_sin_actor(buzon, partida.user_ids)


async def test_o2_deleting_a_hole():
    escenario, partida = await _en_juego()
    a = partida.user_ids[0]
    await _con(CorregirHoyoDePartidaUseCase, escenario, Buzon()).execute(
        partida.id.value, a.value, 1, CorrectHoleBodyDTO(own_score=4), escenario.creador, False
    )
    buzon = Buzon()

    await _con(BorrarHoyoDePartidaUseCase, escenario, buzon).execute(
        partida.id.value, a.value, 1, "own", escenario.creador, False
    )

    _una_vez_sin_actor(buzon, partida.user_ids)


async def test_o3_reopening_a_card():
    escenario, partida = await _en_juego()
    a = partida.user_ids[0]
    entregada = await escenario.uow.partidas.find_by_id(partida.id)
    entregada.entregar(a)
    await escenario.uow.partidas.guardar([entregada])
    buzon = Buzon()

    await _con(ReabrirTarjetaUseCase, escenario, buzon).execute(
        partida.id.value, a.value, escenario.creador, False
    )

    _una_vez_sin_actor(buzon, partida.user_ids)


async def test_o4_marking_a_no_show():
    escenario, partida = await _partida()
    buzon = Buzon()

    await _con(MarcarNoPresentadoUseCase, escenario, buzon).execute(
        partida.id.value, partida.user_ids[0].value, escenario.creador, False
    )

    _una_vez_sin_actor(buzon, partida.user_ids)


async def test_o5_withdrawing_a_player():
    escenario, partida = await _en_juego()
    buzon = Buzon()

    await _con(RetirarJugadorUseCase, escenario, buzon).execute(
        partida.id.value, partida.user_ids[0].value, escenario.creador, False
    )

    _una_vez_sin_actor(buzon, partida.user_ids)


async def test_o6_validating_what_the_lone_player_scored():
    escenario, partida = await _partida(2)
    a = await _solo_en_juego(escenario, partida)
    buzon = Buzon()

    await _con(ValidarLoAnotadoUseCase, escenario, buzon).execute(
        partida.id.value, a.value, escenario.creador, False
    )

    _una_vez_sin_actor(buzon, partida.user_ids)


async def test_o7_closing_the_window():
    escenario, partida = await _en_juego(n=4)
    buzon = Buzon()

    await CerrarFranjaUseCase(
        uow=escenario.uow,
        zonas=escenario.zonas,
        user_repository=escenario.usuarios,
        reloj=lambda: escenario.ahora,
        buzon=buzon,
    ).execute(escenario.manana.id.value, escenario.creador, False)

    _una_vez_sin_actor(buzon, partida.user_ids)


async def test_o8_withdrawing_a_fourball_player():
    e = _Escena()
    await e.guardar()
    buzon = Buzon()

    await WithdrawMatchPlayerUseCase(e.uow, ScoringService(), buzon=buzon).execute(
        str(e.match.id), CREADOR, str(e.a1)
    )

    _una_vez_sin_actor(
        buzon, [p.user_id for p in (*e.match.team_a_players, *e.match.team_b_players)]
    )
