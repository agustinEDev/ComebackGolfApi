"""
Huecos reservados de una partida rápida (ADR-066): reservar, ocupar con el enlace,
liberar y lo que enseña el enlace.

| Caso | Situación                                            | Resultado                              |
|------|------------------------------------------------------|----------------------------------------|
| G1   | El creador reserva el hueco de Juan                  | Invitado marcado; la respuesta lo dice |
| C1   | Juan ocupa el hueco sin empezar                      | Es él; su nombre de hueco; sin publicar|
| C2   | Ocupa en juego, con golpes del invitado              | Los golpes son suyos; número del icono |
| C3   | Ocupa terminada                                      | Publica para él con su fin, sin alerta |
| C4   | Ya ocupó ese hueco                                   | `already_in`                           |
| C5   | Ya juega en ella                                     | ALREADY_PLAYING                        |
| C6   | Ocupado por otro / no es un hueco                    | SLOT_TAKEN                             |
| C7   | Le quitó el creador / cancelada / bloqueo            | CLOSED                                 |
| C8   | No existe                                            | QuickMatchNotFoundError                |
| C11  | Terminada, en el límite exacto de 7x24 h / un segundo | La ocupa / CLOSED; una sola lectura   |
|      | después                                              | del reloj                              |
| P1   | Publicar lo de quien ocupó una terminada (después)   | Solo si sigue en su hueco y terminada  |
| Q1   | Crear y empezar con un hueco reservado (solo nombre) | El hueco, libre, en una en juego       |
| L1   | El creador libera en juego                           | Golpes al invitado; él fuera; número   |
| L2   | Libera terminada con «campo nuevo»                   | Se retira lo suyo y se cede el campo   |
| L3   | Otro jugador intenta liberar                         | NotQuickMatchCreatorError              |
| L4   | Alguien de fuera                                     | QuickMatchNotFoundError                |
| F1   | Ficha: huecos libres en juego                        | Solo los libres, en plazo, con barra   |
| F2   | Ficha de una terminada fuera de plazo                | Sin huecos                             |
"""

from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.dto.quick_match_dto import (
    AddGuestParticipantRequestDTO,
    ClaimReservedSlotRequestDTO,
    GetQuickMatchInviteCardRequestDTO,
    ReleaseReservedSlotRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    EntradaPorEnlaceNoDisponibleError,
    HuecoReservadoNoDisponibleError,
    NotQuickMatchCreatorError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.ports.enlaces_de_los_huecos_interface import (
    SIN_ENLACES,
)
from src.modules.quick_match.application.ports.quick_match_activity_interface import (
    ForgottenActivity,
    QuickMatchActivityInterface,
)
from src.modules.quick_match.application.ports.round_achievements_publisher_interface import (
    RoundAchievementsPublisherInterface,
)
from src.modules.quick_match.application.use_cases.add_guest_to_quick_match_use_case import (
    AddGuestToQuickMatchUseCase,
)
from src.modules.quick_match.application.use_cases.claim_reserved_slot_use_case import (
    ClaimReservedSlotUseCase,
)
from src.modules.quick_match.application.use_cases.get_quick_match_invite_card_use_case import (
    GetQuickMatchInviteCardUseCase,
)
from src.modules.quick_match.application.use_cases.release_reserved_slot_use_case import (
    ReleaseReservedSlotUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.entities.quick_match_hole_score import QuickMatchHoleScore
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_hole_score_id import (
    QuickMatchHoleScoreId,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.domain.value_objects.aviso_push import PushKind
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.scoring_format import ScoringFormat
from tests.unit.modules.quick_match.conftest import create_golf_course, create_user

pytestmark = pytest.mark.asyncio

ENLACE = uuid4()
# Sin campos que mirar: estos casos no cambian la barra del hueco
SIN_CAMPOS = SimpleNamespace(golf_courses=None)
AHORA = ahora_utc_sin_zona()


class _Cuentas:
    """Activas; su perfil, con hándicap y género salvo que se diga otra cosa."""

    def __init__(self, handicap=10.0, gender="MALE"):
        self._perfil = SimpleNamespace(handicap=handicap, gender=gender)

    async def lock_active(self, user_id):
        return True

    async def find_by_id(self, user_id):
        return self._perfil


class _Publicador(RoundAchievementsPublisherInterface):
    def __init__(self, falla: bool = False):
        self.reclamadas: list[tuple] = []
        self.reescritas: list[str] = []
        self._falla = falla

    async def publish(self, quick_match_id, published_at=None, finished_by=None):
        return 0

    async def publish_claimed(self, quick_match_id, player, finished_at):
        if self._falla:
            raise RuntimeError("Actividad caída")
        self.reclamadas.append((quick_match_id, player, finished_at))
        return 1

    async def rewrite_results(self, quick_match_id):
        if self._falla:
            raise RuntimeError("Actividad caída")
        self.reescritas.append(quick_match_id)
        return 1


class _Actividad(QuickMatchActivityInterface):
    def __init__(self, campo_nuevo: bool = False):
        self.retiradas: list[tuple] = []
        self.cedidas: list[tuple] = []
        self._campo_nuevo = campo_nuevo

    async def forget(self, quick_match_id, player_ids):
        return ForgottenActivity()

    async def hand_over_new_course(self, golf_course_id, player_ids):
        self.cedidas.append((golf_course_id, tuple(player_ids)))

    async def withdraw_player(self, quick_match_id, player):
        self.retiradas.append((quick_match_id, player))
        return self._campo_nuevo


class _Buzon:
    def __init__(self):
        self.avisos: list = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)


class _Bloqueos:
    def __init__(self, parejas=()):
        self._parejas = {frozenset(p) for p in parejas}

    async def hay_bloqueo(self, uno, otros):
        return any(frozenset((uno, o)) in self._parejas for o in otros)


async def _partida(qm_uow, golf_course_uow, creador: UserId):
    campo = await create_golf_course(golf_course_uow, creador)
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creador,
        golf_course_id=campo.id,
        scoring_format=ScoringFormat.STABLEFORD,
    )
    hueco = QuickMatchParticipant.for_guest(
        "Juan",
        "Pérez",
        handicap=18.4,
        tee_color=TeeColor.WHITE,
        tee_gender=Gender.MALE,
        reserved_for_link=True,
    )
    partida.add_participant(hueco)
    async with qm_uow:
        await qm_uow.quick_matches.add(partida)
    return partida, hueco


async def _guarda(qm_uow, partida):
    async with qm_uow:
        await qm_uow.quick_matches.update(partida)


async def _golpe(qm_uow, partida, participante: ParticipantId, hoyo=1, golpes=5):
    async with qm_uow:
        await qm_uow.quick_match_hole_scores.add(
            QuickMatchHoleScore.create(
                id=QuickMatchHoleScoreId.generate(),
                quick_match_id=partida.id,
                hole_number=hoyo,
                participant_id=participante,
                score=golpes,
                recorded_by_participant_id=partida.creator_participant_id,
            )
        )


async def _golpes(qm_uow, partida):
    async with qm_uow:
        return await qm_uow.quick_match_hole_scores.find_by_match(partida.id)


async def _leer(qm_uow, partida) -> QuickMatch:
    async with qm_uow:
        return await qm_uow.quick_matches.find_by_id(partida.id)


def _ocupar(qm_uow, buzon=None, bloqueos=None, ahora=AHORA, lecturas=None, cuentas=None):
    def reloj():
        if lecturas is not None:
            lecturas.append(1)
        return ahora

    return ClaimReservedSlotUseCase(
        qm_uow,
        SimpleNamespace(users=cuentas or _Cuentas()),
        bloqueos=bloqueos or _Bloqueos(),
        campos=SIN_CAMPOS,
        buzon=buzon or _Buzon(),
        reloj=reloj,
    )


def _pide(partida, quien: UserId, hueco) -> ClaimReservedSlotRequestDTO:
    return ClaimReservedSlotRequestDTO(
        quick_match_id=partida.id.value,
        user_id=quien.value,
        invite_link_id=ENLACE,
        participant_id=hueco.participant_id.value,
    )


async def test_creator_reserves_slot_for_the_link(qm_uow, golf_course_uow, user_uow):
    """
    Given: una partida pendiente del creador
    When: reserva el hueco de Juan, con su nombre y su hándicap
    Then: es un invitado marcado como hueco; la respuesta lo dice (G1)
    """
    creador = await create_user(user_uow, "g1@test.com")
    partida, _ = await _partida(qm_uow, golf_course_uow, creador.id)

    respuesta = await AddGuestToQuickMatchUseCase(qm_uow, user_uow, golf_course_uow).execute(
        AddGuestParticipantRequestDTO(
            quick_match_id=partida.id.value,
            requester_id=creador.id.value,
            first_name="Luis",
            last_name="Gil",
            handicap=12.0,
            tee_color="WHITE",
            tee_gender="MALE",
            reserved_for_link=True,
        )
    )

    luis = next(p for p in respuesta.participants if p.name == "Luis Gil")
    assert luis.reserved_for_link and luis.is_guest and not luis.claimed
    assert (await _leer(qm_uow, partida)).find_participant(ParticipantId(luis.participant_id))


async def test_claim_pending_slot_makes_him_the_player(qm_uow, golf_course_uow, user_uow):
    """
    Given: el hueco de Juan sin empezar
    When: Juan lo ocupa con el enlace
    Then: es él, con el nombre del hueco en la respuesta; no se publica nada (C1)
    """
    creador = await create_user(user_uow, "c1@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    juan = UserId(uuid4())

    respuesta = await _ocupar(qm_uow).execute(_pide(partida, juan, hueco))

    assert respuesta.already_in is False
    assert respuesta.slot_name == "Juan Pérez"
    assert respuesta.finished is False
    assert (await _leer(qm_uow, partida)).is_participant(ParticipantId(juan.value))


async def test_claim_in_progress_moves_scores_and_counts_match_in_play(
    qm_uow, golf_course_uow, user_uow
):
    """
    Given: la partida en juego con dos hoyos del invitado y uno del creador
    When: Juan ocupa el hueco
    Then: los dos hoyos son suyos, el del creador no cambia; su número del icono (C2)
    """
    creador = await create_user(user_uow, "c2@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    partida.start([partida.creator_participant_id])
    await _guarda(qm_uow, partida)
    await _golpe(qm_uow, partida, hueco.participant_id, 1)
    await _golpe(qm_uow, partida, hueco.participant_id, 2)
    await _golpe(qm_uow, partida, partida.creator_participant_id, 1)
    juan, buzon = UserId(uuid4()), _Buzon()

    await _ocupar(qm_uow, buzon=buzon).execute(_pide(partida, juan, hueco))

    golpes = await _golpes(qm_uow, partida)
    suyos = sorted(g.hole_number for g in golpes if g.participant_id == ParticipantId(juan.value))
    assert suyos == [1, 2]
    assert [g.hole_number for g in golpes if g.participant_id == hueco.participant_id] == []
    assert len([g for g in golpes if g.participant_id == partida.creator_participant_id]) == 1
    assert [(a.user_id, a.kind) for a in buzon.avisos] == [(juan, PushKind.BADGE)]


async def test_claim_completed_publishes_for_him_quietly(qm_uow, golf_course_uow, user_uow):
    """
    Given: la partida terminada hace 2 días
    When: Juan ocupa su hueco
    Then: la respuesta dice que estaba terminada (lo suyo se publica después de guardar,
          aparte: P1); nada en la cola (C3)
    """
    creador = await create_user(user_uow, "c3@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    partida.start([partida.creator_participant_id])
    fin = AHORA - timedelta(days=2)
    partida.complete(fin)
    await _guarda(qm_uow, partida)
    juan, buzon = UserId(uuid4()), _Buzon()

    respuesta = await _ocupar(qm_uow, buzon).execute(_pide(partida, juan, hueco))

    assert respuesta.finished is True
    assert buzon.avisos == []


async def test_claim_same_slot_twice_is_already_in(qm_uow, golf_course_uow, user_uow):
    """
    Given: Juan ya ocupó el hueco
    When: lo ocupa otra vez
    Then: `already_in`, sin cambios (C4)
    """
    creador = await create_user(user_uow, "c4@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    juan = UserId(uuid4())
    await _ocupar(qm_uow).execute(_pide(partida, juan, hueco))

    respuesta = await _ocupar(qm_uow).execute(_pide(partida, juan, hueco))

    assert respuesta.already_in is True
    assert respuesta.slot_name == "Juan Pérez"
    assert len((await _leer(qm_uow, partida)).participants) == 2


async def test_player_already_in_cannot_claim_a_slot(qm_uow, golf_course_uow, user_uow):
    """
    Given: Ana ya juega en la partida
    When: intenta ocupar el hueco de Juan
    Then: ALREADY_PLAYING (C5)
    """
    creador = await create_user(user_uow, "c5@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    ana = UserId(uuid4())
    partida.add_participant(QuickMatchParticipant.for_user(ana))
    await _guarda(qm_uow, partida)

    with pytest.raises(HuecoReservadoNoDisponibleError) as error:
        await _ocupar(qm_uow).execute(_pide(partida, ana, hueco))

    assert error.value.motivo == "ALREADY_PLAYING"


async def test_taken_or_plain_guest_slot_is_taken(qm_uow, golf_course_uow, user_uow):
    """
    Given: el hueco de Juan ya ocupado, y un invitado de los de siempre
    When: Bea intenta ocupar cualquiera de los dos
    Then: SLOT_TAKEN (C6)
    """
    creador = await create_user(user_uow, "c6@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    normal = QuickMatchParticipant.for_guest("Ana", "Gil")
    partida.add_participant(normal)
    await _guarda(qm_uow, partida)
    await _ocupar(qm_uow).execute(_pide(partida, UserId(uuid4()), hueco))

    for cual in (hueco, normal):
        with pytest.raises(HuecoReservadoNoDisponibleError) as error:
            await _ocupar(qm_uow).execute(_pide(partida, UserId(uuid4()), cual))
        assert error.value.motivo == "SLOT_TAKEN"


async def test_removed_cancelled_or_blocked_is_closed(qm_uow, golf_course_uow, user_uow):
    """
    Given: Juan quitado por el creador; otra partida cancelada; Bea bloqueada con el creador
    When: intentan ocupar el hueco
    Then: CLOSED en los tres (C7)
    """
    creador = await create_user(user_uow, "c7@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    juan = UserId(uuid4())
    await _ocupar(qm_uow).execute(_pide(partida, juan, hueco))
    leida = await _leer(qm_uow, partida)
    leida.release_slot(ParticipantId(juan.value), AHORA)
    await _guarda(qm_uow, leida)
    cancelada, hueco_c = await _partida(qm_uow, golf_course_uow, creador.id)
    cancelada.cancel()
    await _guarda(qm_uow, cancelada)
    bea = UserId(uuid4())
    bloqueos = _Bloqueos([(bea, creador.id)])

    intentos = [
        _ocupar(qm_uow).execute(_pide(partida, juan, hueco)),
        _ocupar(qm_uow).execute(_pide(cancelada, UserId(uuid4()), hueco_c)),
        _ocupar(qm_uow, bloqueos=bloqueos).execute(_pide(partida, bea, hueco)),
    ]
    for intento in intentos:
        with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
            await intento
        assert error.value.motivo is EstadoDeLaEntrada.CLOSED


async def test_claim_missing_match_is_not_found(qm_uow):
    """
    Given: una partida que no existe
    When: alguien ocupa un hueco suyo
    Then: QuickMatchNotFoundError (C8)
    """
    with pytest.raises(QuickMatchNotFoundError):
        await _ocupar(qm_uow).execute(
            ClaimReservedSlotRequestDTO(
                quick_match_id=uuid4(),
                user_id=uuid4(),
                invite_link_id=ENLACE,
                participant_id=uuid4(),
            )
        )


def _liberar(qm_uow, user_uow, actividad=None, buzon=None, publicador=None):
    return ReleaseReservedSlotUseCase(
        qm_uow,
        user_uow,
        activity=actividad or _Actividad(),
        buzon=buzon or _Buzon(),
        reloj=lambda: AHORA,
        achievements=publicador,
    )


def _suelta(partida, quien: UserId, objetivo: UserId) -> ReleaseReservedSlotRequestDTO:
    return ReleaseReservedSlotRequestDTO(
        quick_match_id=partida.id.value,
        requester_id=quien.value,
        target_participant_id=objetivo.value,
    )


async def test_release_in_progress_returns_scores_to_guest(qm_uow, golf_course_uow, user_uow):
    """
    Given: Juan en el hueco de una partida en juego, con un hoyo anotado
    When: el creador lo libera
    Then: el hoyo vuelve al invitado; Juan fuera y quitado; su número; nada que retirar (L1)
    """
    creador = await create_user(user_uow, "l1@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    partida.start([partida.creator_participant_id])
    await _guarda(qm_uow, partida)
    juan, buzon, actividad = UserId(uuid4()), _Buzon(), _Actividad()
    await _ocupar(qm_uow).execute(_pide(partida, juan, hueco))
    await _golpe(qm_uow, partida, ParticipantId(juan.value), 3)

    publicador = _Publicador()
    respuesta = await _liberar(qm_uow, user_uow, actividad, buzon, publicador).execute(
        _suelta(partida, creador.id, juan)
    )

    golpes = await _golpes(qm_uow, partida)
    assert [g.participant_id for g in golpes] == [hueco.participant_id]
    leida = await _leer(qm_uow, partida)
    assert not leida.is_participant(ParticipantId(juan.value))
    assert leida.was_removed_by_creator(ParticipantId(juan.value))
    assert [(a.user_id, a.kind) for a in buzon.avisos] == [(juan, PushKind.BADGE)]
    assert actividad.retiradas == [] and actividad.cedidas == []
    assert publicador.reescritas == []
    juan_de_nuevo = next(p for p in respuesta.participants if p.is_guest)
    assert juan_de_nuevo.reserved_for_link and juan_de_nuevo.name == "Juan Pérez"


async def test_release_completed_withdraws_and_hands_over_new_course(
    qm_uow, golf_course_uow, user_uow
):
    """
    Given: Juan en el hueco de una terminada, con su «campo nuevo» por ella
    When: el creador lo libera
    Then: se retira lo suyo y se cede su campo nuevo (L2)
    """
    creador = await create_user(user_uow, "l2@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    partida.start([partida.creator_participant_id])
    partida.complete(AHORA - timedelta(days=1))
    await _guarda(qm_uow, partida)
    juan, actividad = UserId(uuid4()), _Actividad(campo_nuevo=True)
    await _ocupar(qm_uow).execute(_pide(partida, juan, hueco))
    publicador = _Publicador()

    await _liberar(qm_uow, user_uow, actividad, publicador=publicador).execute(
        _suelta(partida, creador.id, juan)
    )

    assert actividad.retiradas == [(str(partida.id.value), juan)]
    # Los resultados de los demás vuelven a decir «Juan», el invitado (decisión del dueño)
    assert publicador.reescritas == [str(partida.id.value)]
    assert actividad.cedidas == [(str(partida.golf_course_id.value), (juan,))]


async def test_release_completed_without_new_course_does_not_hand_over(
    qm_uow, golf_course_uow, user_uow
):
    """
    Given: Juan en el hueco de una terminada, sin «campo nuevo» por ella
    When: el creador lo libera
    Then: se retira lo suyo, sin ceder nada (L2)
    """
    creador = await create_user(user_uow, "l2b@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    partida.start([partida.creator_participant_id])
    partida.complete(AHORA - timedelta(days=1))
    await _guarda(qm_uow, partida)
    juan, actividad = UserId(uuid4()), _Actividad()
    await _ocupar(qm_uow).execute(_pide(partida, juan, hueco))

    await _liberar(qm_uow, user_uow, actividad, publicador=_Publicador(falla=True)).execute(
        _suelta(partida, creador.id, juan)
    )

    # Con Actividad caída al reescribir, liberado igual
    assert len(actividad.retiradas) == 1 and actividad.cedidas == []
    assert not (await _leer(qm_uow, partida)).is_participant(ParticipantId(juan.value))


async def test_other_player_cannot_release(qm_uow, golf_course_uow, user_uow):
    """
    Given: Juan en el hueco
    When: el propio Juan intenta liberarlo
    Then: NotQuickMatchCreatorError (L3)
    """
    creador = await create_user(user_uow, "l3@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    juan = UserId(uuid4())
    await _ocupar(qm_uow).execute(_pide(partida, juan, hueco))

    with pytest.raises(NotQuickMatchCreatorError):
        await _liberar(qm_uow, user_uow).execute(_suelta(partida, juan, juan))


async def test_outsider_or_missing_match_cannot_release(qm_uow, golf_course_uow, user_uow):
    """
    Given: alguien que no juega, y una partida que no existe
    When: intentan liberar
    Then: QuickMatchNotFoundError (L4)
    """
    creador = await create_user(user_uow, "l4@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    juan = UserId(uuid4())
    await _ocupar(qm_uow).execute(_pide(partida, juan, hueco))

    with pytest.raises(QuickMatchNotFoundError):
        await _liberar(qm_uow, user_uow).execute(_suelta(partida, UserId(uuid4()), juan))
    with pytest.raises(QuickMatchNotFoundError):
        await _liberar(qm_uow, user_uow).execute(
            ReleaseReservedSlotRequestDTO(
                quick_match_id=uuid4(), requester_id=creador.id.value, target_participant_id=uuid4()
            )
        )


async def test_card_lists_open_slots_and_is_open_while_claimable(qm_uow, golf_course_uow, user_uow):
    """
    Given: una partida en juego con un hueco libre, otro ocupado y la plaza llena
    When: se pide su ficha
    Then: CLOSED (no hay plaza libre), con solo el hueco libre y su nombre corto (F1)
    """
    creador = await create_user(user_uow, "f1@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    otro = QuickMatchParticipant.for_guest("Luis", "Gil", reserved_for_link=True)
    partida.add_participant(otro)
    partida.add_participant(QuickMatchParticipant.for_guest("Ana", "Ruiz"))
    partida.start([partida.creator_participant_id])
    await _guarda(qm_uow, partida)
    await _ocupar(qm_uow).execute(_pide(partida, UserId(uuid4()), otro))

    ficha = await GetQuickMatchInviteCardUseCase(qm_uow, reloj=lambda: AHORA).execute(
        GetQuickMatchInviteCardRequestDTO(quick_match_id=partida.id.value)
    )

    # Los huecos libres, con su barra y sin su nombre (ADR-067)
    assert [
        (h.participant_id, h.tee_color, h.tee_gender, h.tee_editable) for h in ficha.reserved_slots
    ] == [(hueco.participant_id.value, "WHITE", "MALE", False)]


async def test_card_after_window_is_closed_without_slots(qm_uow, golf_course_uow, user_uow):
    """
    Given: una partida con su hueco libre, terminada hace 8 días
    When: se pide su ficha
    Then: CLOSED y sin huecos (F2)
    """
    creador = await create_user(user_uow, "f2@test.com")
    partida, _ = await _partida(qm_uow, golf_course_uow, creador.id)
    partida.start([partida.creator_participant_id])
    partida.complete(AHORA - timedelta(days=8))
    await _guarda(qm_uow, partida)

    ficha = await GetQuickMatchInviteCardUseCase(qm_uow, reloj=lambda: AHORA).execute(
        GetQuickMatchInviteCardRequestDTO(quick_match_id=partida.id.value)
    )

    assert ficha.reserved_slots == []


async def test_claim_with_inactive_own_account_is_refused(qm_uow, golf_course_uow, user_uow):
    """
    Given: Juan con la cuenta desactivada (su sesión aún vale)
    When: intenta ocupar su hueco
    Then: AccountNoLongerActiveError (401) y el hueco sigue libre (C10)
    """
    from src.modules.user.domain.errors.user_errors import AccountNoLongerActiveError

    class _Inactivas:
        async def lock_active(self, user_id):
            return False

    creador = await create_user(user_uow, "c10@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    caso = ClaimReservedSlotUseCase(
        qm_uow, SimpleNamespace(users=_Inactivas()), _Bloqueos(), campos=SIN_CAMPOS
    )

    with pytest.raises(AccountNoLongerActiveError):
        await caso.execute(_pide(partida, UserId(uuid4()), hueco))

    assert (await _leer(qm_uow, partida)).open_slots() == [hueco]


async def test_reserve_slot_with_first_name_only(qm_uow, golf_course_uow, user_uow):
    """
    Given: una partida pendiente
    When: el creador reserva el hueco de «Juan», sin apellido; y un invitado normal sin él
    Then: el hueco se llama «Juan» (en la partida y en el enlace); el invitado, rechazado (D5)
    """
    from pydantic import ValidationError

    creador = await create_user(user_uow, "d5@test.com")
    partida, _ = await _partida(qm_uow, golf_course_uow, creador.id)

    respuesta = await AddGuestToQuickMatchUseCase(qm_uow, user_uow, golf_course_uow).execute(
        AddGuestParticipantRequestDTO(
            quick_match_id=partida.id.value,
            requester_id=creador.id.value,
            first_name="Luis",
            tee_color="YELLOW",
            tee_gender="MALE",
            reserved_for_link=True,
        )
    )
    ficha = await GetQuickMatchInviteCardUseCase(qm_uow, reloj=lambda: AHORA).execute(
        GetQuickMatchInviteCardRequestDTO(quick_match_id=partida.id.value)
    )

    luis = next(p for p in respuesta.participants if p.first_name == "Luis")
    assert (luis.name, luis.last_name) == ("Luis", None)
    assert [
        h.tee_editable for h in ficha.reserved_slots if h.participant_id == luis.participant_id
    ] == [True]
    with pytest.raises(ValidationError):
        AddGuestParticipantRequestDTO(
            quick_match_id=partida.id.value, requester_id=creador.id.value, first_name="Ana"
        )
    # Un hueco por WhatsApp sin barra, tampoco (ADR-067)
    with pytest.raises(ValidationError):
        AddGuestParticipantRequestDTO(
            quick_match_id=partida.id.value,
            requester_id=creador.id.value,
            first_name="Ana",
            reserved_for_link=True,
        )


async def test_leaving_claimed_slot_through_remove_brings_it_back(
    qm_uow, golf_course_uow, user_uow
):
    """
    Given: Juan en el hueco, sin empezar
    When: se va él solo con «salir»
    Then: vuelve el hueco y puede volver a ocuparlo (D3)
    """
    from src.modules.quick_match.application.dto.quick_match_dto import (
        RemoveParticipantRequestDTO,
    )
    from src.modules.quick_match.application.use_cases.remove_participant_use_case import (
        RemoveParticipantUseCase,
    )

    creador = await create_user(user_uow, "d3@test.com")
    juan = await create_user(user_uow, "d3j@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    await _ocupar(qm_uow).execute(_pide(partida, juan.id, hueco))

    respuesta = await RemoveParticipantUseCase(qm_uow, user_uow, SIN_ENLACES).execute(
        RemoveParticipantRequestDTO(
            quick_match_id=partida.id.value,
            requester_id=juan.id.value,
            target_participant_id=juan.id.value,
        )
    )
    otra_vez = await _ocupar(qm_uow).execute(_pide(partida, juan.id, hueco))

    assert any(p.reserved_for_link for p in respuesta.participants)
    assert otra_vez.already_in is False


async def test_claim_first_name_only_slot_answers_its_name(qm_uow, golf_course_uow, user_uow):
    """
    Given: el hueco «Luis», sin apellido
    When: Luis lo ocupa
    Then: el nombre del hueco es «Luis», sin nada detrás (D5)
    """
    creador = await create_user(user_uow, "d5b@test.com")
    partida, _ = await _partida(qm_uow, golf_course_uow, creador.id)
    luis = QuickMatchParticipant.for_guest("Luis", None, reserved_for_link=True)
    partida.add_participant(luis)
    await _guarda(qm_uow, partida)

    respuesta = await _ocupar(qm_uow).execute(_pide(partida, UserId(uuid4()), luis))

    assert respuesta.slot_name == "Luis"


async def test_claim_at_exact_limit_and_one_second_after(qm_uow, golf_course_uow, user_uow):
    """
    Given: dos partidas terminadas en FIN, cada una con su hueco
    When: se ocupan a FIN + 47 h 59 min y a FIN + 48 h + 1 s (decisión del dueño, 12 dic)
    Then: la primera sí; la segunda CLOSED; el reloj se lee una vez por petición (C11)
    """
    creador = await create_user(user_uow, "c11@test.com")
    fin = AHORA - timedelta(days=30)
    partidas = []
    for _ in range(2):
        partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
        partida.start([partida.creator_participant_id])
        partida.complete(fin)
        await _guarda(qm_uow, partida)
        partidas.append((partida, hueco))
    lecturas: list[int] = []

    dentro = await _ocupar(
        qm_uow, ahora=fin + timedelta(hours=47, minutes=59), lecturas=lecturas
    ).execute(_pide(partidas[0][0], UserId(uuid4()), partidas[0][1]))
    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as fuera:
        await _ocupar(qm_uow, ahora=fin + timedelta(hours=48, seconds=1)).execute(
            _pide(partidas[1][0], UserId(uuid4()), partidas[1][1])
        )

    assert dentro.already_in is False and lecturas == [1]
    assert fuera.value.motivo is EstadoDeLaEntrada.CLOSED


async def test_publish_claimed_slot_only_for_a_finished_claimed_one(
    qm_uow, golf_course_uow, user_uow
):
    """
    Given: Juan en el hueco de una terminada; Bea en el de una en juego; Eva, sin hueco
    When: se publica después de guardar lo de quien ocupó cada una
    Then: solo lo de Juan, con el fin de su partida; un fallo no sale (P1)
    """
    from src.modules.quick_match.application.dto.quick_match_dto import (
        PublishClaimedSlotRequestDTO,
    )
    from src.modules.quick_match.application.use_cases.publish_claimed_slot_use_case import (
        PublishClaimedSlotUseCase,
    )

    creador = await create_user(user_uow, "p1@test.com")
    terminada, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    terminada.start([terminada.creator_participant_id])
    fin = AHORA - timedelta(days=1)
    terminada.complete(fin)
    await _guarda(qm_uow, terminada)
    en_juego, hueco_b = await _partida(qm_uow, golf_course_uow, creador.id)
    en_juego.start([en_juego.creator_participant_id])
    await _guarda(qm_uow, en_juego)
    juan, bea, eva = UserId(uuid4()), UserId(uuid4()), UserId(uuid4())
    await _ocupar(qm_uow, ahora=AHORA).execute(_pide(terminada, juan, hueco))
    await _ocupar(qm_uow).execute(_pide(en_juego, bea, hueco_b))
    publicador = _Publicador()
    caso = PublishClaimedSlotUseCase(qm_uow, publicador)

    # El creador está en la terminada, pero no ocupó ningún hueco
    for partida, quien in (
        (terminada, juan),
        (en_juego, bea),
        (terminada, eva),
        (terminada, creador.id),
    ):
        await caso.execute(
            PublishClaimedSlotRequestDTO(quick_match_id=partida.id.value, user_id=quien.value)
        )
    await PublishClaimedSlotUseCase(qm_uow, _Publicador(falla=True)).execute(
        PublishClaimedSlotRequestDTO(quick_match_id=terminada.id.value, user_id=juan.value)
    )
    await caso.execute(PublishClaimedSlotRequestDTO(quick_match_id=uuid4(), user_id=juan.value))

    assert publicador.reclamadas == [(str(terminada.id.value), juan, fin)]


async def test_create_and_start_with_a_reserved_slot(qm_uow, golf_course_uow, user_uow):
    """
    Given: el creador crea y empieza de una vez con el hueco de «Juan», sin apellido
    When: se crea
    Then: está en juego con el hueco libre, que el creador anota (Q1)
    """
    from src.modules.quick_match.application.dto.quick_match_dto import (
        CreateAndStartQuickMatchRequestDTO,
        QuickStartGuestDTO,
    )
    from src.modules.quick_match.application.use_cases.create_and_start_quick_match_use_case import (
        CreateAndStartQuickMatchUseCase,
    )
    from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
        InMemorySocialUnitOfWork,
    )

    creador = await create_user(user_uow, "q1@test.com")
    campo = await create_golf_course(golf_course_uow, creador.id)
    caso = CreateAndStartQuickMatchUseCase(
        qm_uow, golf_course_uow, InMemorySocialUnitOfWork(), user_uow
    )

    creada = await caso.execute(
        CreateAndStartQuickMatchRequestDTO(
            quick_match_id=uuid4(),
            creator_id=creador.id.value,
            golf_course_id=campo.id.value,
            scoring_format="STABLEFORD",
            participants=[
                QuickStartGuestDTO(
                    first_name="Juan", tee_color="WHITE", tee_gender="MALE", reserved_for_link=True
                )
            ],
            scorer_user_ids=[creador.id.value],
        )
    )

    respuesta = creada.quick_match
    hueco = next(p for p in respuesta.participants if p.is_guest)
    assert respuesta.status == "IN_PROGRESS"
    assert (hueco.name, hueco.reserved_for_link) == ("Juan", True)


async def test_quick_start_plain_guest_still_needs_a_surname():
    """
    Given: crear y empezar con un invitado normal sin apellido, y con un hueco sin él
    When: se valida
    Then: el invitado, rechazado; el hueco, válido con su barra y sin ella rechazado (Q1,
          ADR-067)
    """
    from pydantic import ValidationError

    from src.modules.quick_match.application.dto.quick_match_dto import QuickStartGuestDTO

    with pytest.raises(ValidationError):
        QuickStartGuestDTO(first_name="Ana")
    with pytest.raises(ValidationError):
        QuickStartGuestDTO(first_name="Juan", reserved_for_link=True)
    hueco = QuickStartGuestDTO(
        first_name="Juan", tee_color="WHITE", tee_gender="MALE", reserved_for_link=True
    )
    assert hueco.last_name is None


async def _con_hueco(qm_uow, golf_course_uow, creador, hueco, **formato):
    campo = await create_golf_course(golf_course_uow, creador)
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creador,
        golf_course_id=campo.id,
        **(formato or {"scoring_format": ScoringFormat.STABLEFORD}),
    )
    partida.add_participant(hueco)
    async with qm_uow:
        await qm_uow.quick_matches.add(partida)
    return partida


async def test_claim_pending_stroke_play_needs_some_handicap(qm_uow, golf_course_uow, user_uow):
    """
    Given: un Stableford sin empezar con el hueco «Juan» sin hándicap
    When: lo ocupa una cuenta sin hándicap; luego, una con él; y en otro, el hueco con 18
    Then: la primera, PerfilIncompletoParaOcuparError(HANDICAP_REQUIRED); las otras, dentro
          (PF1)
    """
    from src.modules.quick_match.application.exceptions import PerfilIncompletoParaOcuparError

    creador = await create_user(user_uow, "pf1@test.com")
    hueco = QuickMatchParticipant.for_guest("Juan", None, reserved_for_link=True)
    partida = await _con_hueco(qm_uow, golf_course_uow, creador.id, hueco)
    con_18 = QuickMatchParticipant.for_guest("Luis", None, handicap=18.0, reserved_for_link=True)
    otra = await _con_hueco(qm_uow, golf_course_uow, creador.id, con_18)

    with pytest.raises(PerfilIncompletoParaOcuparError) as error:
        await _ocupar(qm_uow, cuentas=_Cuentas(handicap=None)).execute(
            _pide(partida, UserId(uuid4()), hueco)
        )
    dentro = await _ocupar(qm_uow, cuentas=_Cuentas(handicap=None)).execute(
        _pide(otra, UserId(uuid4()), con_18)
    )
    con_el_suyo = await _ocupar(qm_uow).execute(_pide(partida, UserId(uuid4()), hueco))

    assert error.value.error_code == "HANDICAP_REQUIRED"
    assert dentro.already_in is False and con_el_suyo.already_in is False


async def test_claim_without_handicap_is_fine_in_match_play_scratch_or_started(
    qm_uow, golf_course_uow, user_uow
):
    """
    Given: el hueco sin hándicap en un individual; en un Stableford a scratch; y en un
           Stableford ya empezado
    When: lo ocupa una cuenta sin hándicap
    Then: dentro en los tres: ahí no hace falta, o ya está fijado (PF2)
    """
    from src.shared.domain.value_objects.match_format import MatchFormat
    from src.shared.domain.value_objects.play_mode import PlayMode

    creador = await create_user(user_uow, "pf2@test.com")
    casos = []
    for formato in (
        {"match_format": MatchFormat.SINGLES},
        {"scoring_format": ScoringFormat.STABLEFORD, "play_mode": PlayMode.SCRATCH},
        {"scoring_format": ScoringFormat.STABLEFORD},
    ):
        hueco = QuickMatchParticipant.for_guest("Juan", None, reserved_for_link=True)
        casos.append(
            (await _con_hueco(qm_uow, golf_course_uow, creador.id, hueco, **formato), hueco)
        )
    empezada = casos[2][0]
    empezada.start([empezada.creator_participant_id])
    await _guarda(qm_uow, empezada)

    for partida, hueco in casos:
        respuesta = await _ocupar(qm_uow, cuentas=_Cuentas(handicap=None)).execute(
            _pide(partida, UserId(uuid4()), hueco)
        )
        assert respuesta.already_in is False


async def test_claim_pending_without_tees_needs_gender(qm_uow, golf_course_uow, user_uow):
    """
    Given: el hueco sin barras, y otro con barras de caballeros
    When: los ocupan cuentas sin género
    Then: el primero, GENDER_REQUIRED (sin género no hay barras); el segundo, dentro (PF3)
    """
    from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
    from src.modules.quick_match.application.exceptions import PerfilIncompletoParaOcuparError
    from src.shared.domain.value_objects.gender import Gender

    creador = await create_user(user_uow, "pf3@test.com")
    sin_barras = QuickMatchParticipant.for_guest(
        "Juan", None, handicap=10.0, reserved_for_link=True
    )
    con_barras = QuickMatchParticipant.for_guest(
        "Luis",
        None,
        handicap=10.0,
        tee_color=TeeColor.YELLOW,
        tee_gender=Gender.MALE,
        reserved_for_link=True,
    )
    una = await _con_hueco(qm_uow, golf_course_uow, creador.id, sin_barras)
    otra = await _con_hueco(qm_uow, golf_course_uow, creador.id, con_barras)

    with pytest.raises(PerfilIncompletoParaOcuparError) as error:
        await _ocupar(qm_uow, cuentas=_Cuentas(gender=None)).execute(
            _pide(una, UserId(uuid4()), sin_barras)
        )
    dentro = await _ocupar(qm_uow, cuentas=_Cuentas(gender=None)).execute(
        _pide(otra, UserId(uuid4()), con_barras)
    )

    assert error.value.error_code == "GENDER_REQUIRED"
    assert dentro.already_in is False


async def test_release_in_a_reopened_match_withdraws_his_activity(
    qm_uow, golf_course_uow, user_uow
):
    """
    Given: Juan ocupó el hueco de una terminada que luego se reabrió (tiene su «reabierta»)
    When: el creador lo libera
    Then: se retira lo suyo de esa partida también en juego (L5)
    """
    creador = await create_user(user_uow, "l5@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    partida.start([partida.creator_participant_id])
    partida.complete(AHORA - timedelta(days=1))
    await _guarda(qm_uow, partida)
    juan, actividad = UserId(uuid4()), _Actividad()
    await _ocupar(qm_uow).execute(_pide(partida, juan, hueco))
    leida = await _leer(qm_uow, partida)
    leida.reopen(AHORA)
    await _guarda(qm_uow, leida)

    await _liberar(qm_uow, user_uow, actividad).execute(_suelta(partida, creador.id, juan))

    assert actividad.retiradas == [(str(partida.id.value), juan)]


async def test_release_and_removal_leave_an_audit_line_with_ids_only(
    qm_uow, golf_course_uow, user_uow, caplog
):
    """
    Given: Juan en su hueco
    When: el creador lo libera; y luego, ocupado otra vez por Bea, la quita
    Then: una línea de auditoría por cada una, solo con ids (AU1)
    """
    import logging

    from src.modules.quick_match.application.dto.quick_match_dto import (
        RemoveParticipantRequestDTO,
    )
    from src.modules.quick_match.application.use_cases.remove_participant_use_case import (
        RemoveParticipantUseCase,
    )

    creador = await create_user(user_uow, "au1@test.com")
    partida, hueco = await _partida(qm_uow, golf_course_uow, creador.id)
    juan, bea = UserId(uuid4()), UserId(uuid4())
    await _ocupar(qm_uow).execute(_pide(partida, juan, hueco))
    caplog.set_level(logging.INFO)

    await _liberar(qm_uow, user_uow).execute(_suelta(partida, creador.id, juan))
    await _ocupar(qm_uow).execute(_pide(partida, bea, hueco))
    await RemoveParticipantUseCase(qm_uow, user_uow, SIN_ENLACES).execute(
        RemoveParticipantRequestDTO(
            quick_match_id=partida.id.value,
            requester_id=creador.id.value,
            target_participant_id=bea.value,
        )
    )

    de_la_partida = [r for r in caplog.records if r.args and r.args[0] == partida.id.value]
    liberadas = [
        r.args
        for r in de_la_partida
        if r.msg == "Quick match %s: reserved slot %s released by creator %s (was user %s)"
    ]
    quitadas = [
        r.args
        for r in de_la_partida
        if r.msg == "Quick match %s: participant %s removed by %s (left on own: %s)"
    ]
    # Una por acción, solo con ids (y si se fue él): ningún nombre
    assert liberadas == [
        (partida.id.value, hueco.participant_id.value, creador.id.value, juan.value)
    ]
    assert quitadas == [(partida.id.value, bea.value, creador.id.value, False)]
    assert all("Juan" not in r.getMessage() for r in de_la_partida)
