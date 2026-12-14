"""
Entrar en una partida rápida con el enlace de invitación (ADR-066), y lo que el enlace
enseña de ella.

| Caso | Situación                                     | Resultado                                |
|------|-----------------------------------------------|------------------------------------------|
| Q1   | PENDING con hueco, sin ser amigos             | Participante con el enlace, sin barras   |
| Q2   | Ya era participante                           | Idempotente: `already_in`                |
| Q3   | Empezada                                      | No disponible: CLOSED                    |
| Q4   | Con 4 jugadores                               | No disponible: FULL                      |
| Q5   | Fourball                                      | Entra sin equipo: lo pone el creador     |
| Q6   | No existe                                     | QuickMatchNotFoundError                  |
| Q7   | Le quitó el creador                           | No disponible: CLOSED                    |
| Q8   | Se fue él solo                                | Vuelve a entrar                          |
| F1   | Ficha de una PENDING con hueco                | OPEN, plazas libres, creador, formato    |
| F2   | Ficha de una llena / empezada                 | FULL / CLOSED                            |
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.quick_match.application.dto.quick_match_dto import (
    GetQuickMatchInviteCardRequestDTO,
    JoinQuickMatchByLinkRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    EntradaPorEnlaceNoDisponibleError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.use_cases.get_quick_match_invite_card_use_case import (
    GetQuickMatchInviteCardUseCase,
)
from src.modules.quick_match.application.use_cases.join_quick_match_by_invite_link_use_case import (
    JoinQuickMatchByInviteLinkUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.scoring_format import ScoringFormat

pytestmark = pytest.mark.asyncio


def _ficha(partida):
    return GetQuickMatchInviteCardRequestDTO(quick_match_id=partida.id.value)


ENLACE = uuid4()


class _Cuentas:
    """Todas activas: entrar bloquea la cuenta (ADR-059)."""

    def __init__(self):
        self.bloqueadas: list[UserId] = []

    async def lock_active(self, user_id):
        self.bloqueadas.append(user_id)
        return True


async def _partida(qm_uow, creador, **formato) -> QuickMatch:
    formato = formato or {"scoring_format": ScoringFormat.STABLEFORD}
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creador,
        golf_course_id=GolfCourseId(uuid4()),
        name="Domingo en La Reserva",
        **formato,
    )
    async with qm_uow:
        await qm_uow.quick_matches.add(partida)
    return partida


async def _entrar(qm_uow, partida, user_id, cuentas=None):
    caso = JoinQuickMatchByInviteLinkUseCase(qm_uow, SimpleNamespace(users=cuentas or _Cuentas()))
    return await caso.execute(
        JoinQuickMatchByLinkRequestDTO(
            quick_match_id=partida.id.value, user_id=user_id.value, invite_link_id=ENLACE
        )
    )


async def _leer(qm_uow, partida) -> QuickMatch:
    async with qm_uow:
        return await qm_uow.quick_matches.find_by_id(partida.id)


async def test_join_pending_match_with_room_adds_participant_with_link(qm_uow):
    """
    Given: una partida PENDING con hueco y alguien que no es amigo del creador
    When: entra con el enlace
    Then: es participante, sin equipo ni barras, con el enlace y su cuenta bloqueada
    """
    partida = await _partida(qm_uow, UserId(uuid4()))
    juan = UserId(uuid4())
    cuentas = _Cuentas()

    respuesta = await _entrar(qm_uow, partida, juan, cuentas)

    dentro = (await _leer(qm_uow, partida)).find_participant(ParticipantId(juan.value))
    assert respuesta.already_in is False
    assert dentro is not None
    assert dentro.joined_via_link_id == ENLACE
    assert dentro.team is None and dentro.tee_color is None
    assert juan in cuentas.bloqueadas


async def test_join_when_already_participant_is_idempotent(qm_uow):
    """
    Given: alguien que ya está en la partida
    When: entra otra vez con el enlace
    Then: `already_in` y la partida sigue igual
    """
    partida = await _partida(qm_uow, UserId(uuid4()))
    juan = UserId(uuid4())
    await _entrar(qm_uow, partida, juan)

    respuesta = await _entrar(qm_uow, partida, juan)

    assert respuesta.already_in is True
    assert len((await _leer(qm_uow, partida)).participants) == 2


async def test_join_started_match_is_not_available_closed(qm_uow):
    """
    Given: una partida ya empezada
    When: alguien entra con el enlace
    Then: no disponible con motivo CLOSED
    """
    creador = UserId(uuid4())
    partida = await _partida(qm_uow, creador)
    partida.start([ParticipantId(creador.value)])
    async with qm_uow:
        await qm_uow.quick_matches.update(partida)

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await _entrar(qm_uow, partida, UserId(uuid4()))

    assert error.value.motivo is EstadoDeLaEntrada.CLOSED


async def test_join_match_with_four_players_is_not_available_full(qm_uow):
    """
    Given: una partida libre con 4 jugadores
    When: un quinto entra con el enlace
    Then: no disponible con motivo FULL
    """
    partida = await _partida(qm_uow, UserId(uuid4()))
    for _ in range(3):
        await _entrar(qm_uow, partida, UserId(uuid4()))

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await _entrar(qm_uow, partida, UserId(uuid4()))

    assert error.value.motivo is EstadoDeLaEntrada.FULL


async def test_join_fourball_enters_without_team(qm_uow):
    """
    Given: un Fourball con el equipo A completo (el creador y otro)
    When: alguien entra con el enlace
    Then: entra sin equipo, pendiente de que el creador se lo ponga (no se elige solo)
    """
    partida = await _partida(qm_uow, UserId(uuid4()), match_format=MatchFormat.FOURBALL)
    partida.add_participant(QuickMatchParticipant.for_user(UserId(uuid4()), team="A"))
    async with qm_uow:
        await qm_uow.quick_matches.update(partida)
    juan = UserId(uuid4())

    await _entrar(qm_uow, partida, juan)

    leida = await _leer(qm_uow, partida)
    assert leida.find_participant(ParticipantId(juan.value)).team is None
    assert leida.participants_without_team() == [ParticipantId(juan.value)]


async def test_join_missing_match_raises_not_found(qm_uow):
    """
    Given: una partida que no existe
    When: alguien entra con el enlace
    Then: QuickMatchNotFoundError
    """
    fantasma = SimpleNamespace(id=QuickMatchId.generate())

    with pytest.raises(QuickMatchNotFoundError):
        await _entrar(qm_uow, fantasma, UserId(uuid4()))


async def test_card_pending_match_with_room_is_open(qm_uow):
    """
    Given: una partida libre PENDING con su creador solo
    When: se pide su ficha para el enlace
    Then: OPEN, 3 plazas libres, su creador, nombre, campo y formato
    """
    creador = UserId(uuid4())
    partida = await _partida(qm_uow, creador)

    ficha = await GetQuickMatchInviteCardUseCase(qm_uow).execute(_ficha(partida))

    assert ficha.state == "OPEN"
    assert ficha.free_places == 3
    assert ficha.creator_id == creador.value
    assert ficha.name == "Domingo en La Reserva"
    assert ficha.golf_course_id == partida.golf_course_id.value
    assert ficha.format == "STABLEFORD"


async def test_card_full_or_started_match_says_so(qm_uow):
    """
    Given: una partida llena y otra empezada
    When: se pide la ficha de cada una
    Then: FULL y CLOSED
    """
    llena = await _partida(qm_uow, UserId(uuid4()), match_format=MatchFormat.SINGLES)
    await _entrar(qm_uow, llena, UserId(uuid4()))
    creador = UserId(uuid4())
    empezada = await _partida(qm_uow, creador)
    empezada.start([ParticipantId(creador.value)])
    async with qm_uow:
        await qm_uow.quick_matches.update(empezada)

    caso = GetQuickMatchInviteCardUseCase(qm_uow)

    assert (await caso.execute(_ficha(llena))).state == "FULL"
    assert (await caso.execute(_ficha(empezada))).state == "CLOSED"


async def test_join_after_creator_removed_you_is_closed(qm_uow):
    """
    Given: Juan entró por el enlace y el creador le quitó
    When: vuelve a entrar con el enlace
    Then: no disponible: CLOSED, y sigue fuera
    """
    partida = await _partida(qm_uow, UserId(uuid4()))
    juan = UserId(uuid4())
    await _entrar(qm_uow, partida, juan)
    leida = await _leer(qm_uow, partida)
    leida.remove_participant(ParticipantId(juan.value), by_creator=True)
    async with qm_uow:
        await qm_uow.quick_matches.update(leida)

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await _entrar(qm_uow, partida, juan)

    assert error.value.motivo is EstadoDeLaEntrada.CLOSED
    assert not (await _leer(qm_uow, partida)).is_participant(ParticipantId(juan.value))


async def test_join_after_leaving_alone_enters_again(qm_uow):
    """
    Given: Juan entró por el enlace y se fue él solo
    When: vuelve con el enlace
    Then: vuelve a estar dentro
    """
    partida = await _partida(qm_uow, UserId(uuid4()))
    juan = UserId(uuid4())
    await _entrar(qm_uow, partida, juan)
    leida = await _leer(qm_uow, partida)
    leida.remove_participant(ParticipantId(juan.value))
    async with qm_uow:
        await qm_uow.quick_matches.update(leida)

    respuesta = await _entrar(qm_uow, partida, juan)

    assert respuesta.already_in is False
    assert (await _leer(qm_uow, partida)).is_participant(ParticipantId(juan.value))


async def test_card_lists_players_with_account(qm_uow):
    """
    Given: una partida con el creador, Juan (cuenta) y un invitado sin cuenta
    When: se pide su ficha
    Then: `player_ids` son los dos con cuenta
    """
    creador = UserId(uuid4())
    partida = await _partida(qm_uow, creador)
    juan = UserId(uuid4())
    await _entrar(qm_uow, partida, juan)
    leida = await _leer(qm_uow, partida)
    leida.add_participant(QuickMatchParticipant.for_guest("Pepe", "Invitado"))
    async with qm_uow:
        await qm_uow.quick_matches.update(leida)

    ficha = await GetQuickMatchInviteCardUseCase(qm_uow).execute(_ficha(partida))

    assert set(ficha.player_ids) == {creador.value, juan.value}


class _BloqueosEnLaPartida:
    """Bloqueos fijos entre parejas; apunta contra quién se preguntó."""

    def __init__(self, *parejas):
        self.parejas = {frozenset(p) for p in parejas}
        self.preguntas: list[set] = []

    async def hay_bloqueo(self, uno, otros):
        self.preguntas.append(set(otros))
        return any(frozenset({uno, otro}) in self.parejas for otro in otros)


async def test_join_checks_blocks_with_players_inside_the_lock(qm_uow):
    """
    Given: Bea ya dentro de la partida; Carla tiene un bloqueo con Bea
    When: Carla entra con el enlace
    Then: CLOSED: los bloqueos se miran con los que juegan ahora, con la partida bloqueada
          (B1), y se pregunta por todos los que tienen cuenta (con el creador)
    """
    creador, bea, carla = UserId(uuid4()), UserId(uuid4()), UserId(uuid4())
    partida = await _partida(qm_uow, creador)
    await _entrar(qm_uow, partida, bea)
    bloqueos = _BloqueosEnLaPartida((bea, carla))
    caso = JoinQuickMatchByInviteLinkUseCase(
        qm_uow, SimpleNamespace(users=_Cuentas()), bloqueos=bloqueos
    )

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await caso.execute(
            JoinQuickMatchByLinkRequestDTO(
                quick_match_id=partida.id.value, user_id=carla.value, invite_link_id=ENLACE
            )
        )

    assert error.value.motivo is EstadoDeLaEntrada.CLOSED
    assert bloqueos.preguntas == [{creador, bea}]
    assert not (await _leer(qm_uow, partida)).is_participant(ParticipantId(carla.value))
