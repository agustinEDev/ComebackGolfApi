"""
ReopenQuickMatchUseCase: el creador reabre una partida terminada (API #146, ADR-065).

| Caso | Quién / partida                                   | Resultado                                  |
|------|---------------------------------------------------|--------------------------------------------|
| R1   | El creador, terminada hace 3 días                  | En juego; Actividad avisada una vez        |
| R2   | El creador, pasados los 7 días                    | REOPEN_WINDOW_CLOSED; nada cambia          |
| R4   | El creador, en juego                              | QUICK_MATCH_NOT_COMPLETED                  |
| R5   | Otro jugador de la partida                        | NotQuickMatchCreatorError (403)            |
| R6   | Alguien de fuera, o una que no existe             | QuickMatchNotFoundError (404)              |
| R7   | El creador la tiró a la papelera                  | QuickMatchNotFoundError (404)              |
| A5   | A quién avisa                                     | Con cuenta activa, sin el creador, sin     |
|      |                                                   | invitados ni quien la tiró; retira de todos |
| R10  | Actividad falla                                   | El fallo sale (la transacción se deshace)  |
| D1   | La respuesta                                      | En juego, `can_reopen` False               |
"""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from src.modules.quick_match.application.dto.quick_match_dto import ReopenQuickMatchRequestDTO
from src.modules.quick_match.application.exceptions import (
    NotQuickMatchCreatorError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.ports.quick_match_reopening_interface import (
    QuickMatchReopeningInterface,
    ReopenedQuickMatch,
)
from src.modules.quick_match.application.use_cases.reopen_quick_match_use_case import (
    ReopenQuickMatchUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    QuickMatchNotCompletedViolation,
    ReopenWindowClosedViolation,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.scoring_format import ScoringFormat
from tests.unit.modules.quick_match.conftest import create_golf_course, create_user, unique_email

pytestmark = pytest.mark.asyncio

TERMINADA = datetime(2026, 12, 6, 12, 0)
AHORA = TERMINADA + timedelta(days=3)


class _Actividad(QuickMatchReopeningInterface):
    def __init__(self, falla: Exception | None = None):
        self.reabiertas: list[ReopenedQuickMatch] = []
        self._falla = falla

    async def reopened(self, reopened: ReopenedQuickMatch) -> None:
        if self._falla is not None:
            raise self._falla
        self.reabiertas.append(reopened)


async def _terminada(qm_uow, golf_course_uow, creador, *otros, terminar=True):
    campo = await create_golf_course(golf_course_uow, creador)
    qm = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creador,
        golf_course_id=campo.id,
        scoring_format=ScoringFormat.STABLEFORD,
    )
    for otro in otros:
        qm.add_participant(otro)
    qm.start([qm.creator_participant_id])
    if terminar:
        qm.complete(TERMINADA)
    async with qm_uow:
        await qm_uow.quick_matches.add(qm)
    return qm, campo


def _caso(qm_uow, user_uow, golf_course_uow, actividad, ahora=AHORA):
    return ReopenQuickMatchUseCase(
        qm_uow, user_uow, golf_course_uow, actividad, reloj=lambda: ahora
    )


def _pide(qm, quien: UserId) -> ReopenQuickMatchRequestDTO:
    return ReopenQuickMatchRequestDTO(quick_match_id=qm.id.value, requester_id=quien.value)


class TestWhoCanReopen:
    async def test_r1_the_creator_inside_the_window(self, qm_uow, user_uow, golf_course_uow):
        """
        Given: Una partida de Ana terminada hace 3 días
        When: Ana la reabre
        Then: Vuelve a estar en juego, y la respuesta ya no ofrece reabrirla
        """
        ana = await create_user(user_uow, unique_email("ana"))
        qm, _ = await _terminada(qm_uow, golf_course_uow, ana.id)
        actividad = _Actividad()

        respuesta = await _caso(qm_uow, user_uow, golf_course_uow, actividad).execute(
            _pide(qm, ana.id)
        )

        guardada = await qm_uow.quick_matches.find_by_id(qm.id)
        assert guardada.status == QuickMatchStatus.IN_PROGRESS
        assert guardada.reopened_at == AHORA
        assert respuesta.status == "IN_PROGRESS"
        assert respuesta.can_reopen is False
        assert respuesta.finished_at is None
        # La web distingue una reabierta: cuándo, y que no se puede cancelar
        assert respuesta.reopened_at.replace(tzinfo=None) == AHORA
        assert respuesta.reopened_at.tzinfo is not None
        assert respuesta.can_cancel is False
        assert len(actividad.reabiertas) == 1

    async def test_r2_after_the_window(self, qm_uow, user_uow, golf_course_uow):
        ana = await create_user(user_uow, unique_email("ana"))
        qm, _ = await _terminada(qm_uow, golf_course_uow, ana.id)
        actividad = _Actividad()

        with pytest.raises(ReopenWindowClosedViolation):
            await _caso(
                qm_uow, user_uow, golf_course_uow, actividad, TERMINADA + timedelta(days=8)
            ).execute(_pide(qm, ana.id))

        assert (await qm_uow.quick_matches.find_by_id(qm.id)).status == QuickMatchStatus.COMPLETED
        assert actividad.reabiertas == []

    async def test_r4_one_in_play(self, qm_uow, user_uow, golf_course_uow):
        ana = await create_user(user_uow, unique_email("ana"))
        qm, _ = await _terminada(qm_uow, golf_course_uow, ana.id, terminar=False)

        with pytest.raises(QuickMatchNotCompletedViolation):
            await _caso(qm_uow, user_uow, golf_course_uow, _Actividad()).execute(_pide(qm, ana.id))

    async def test_r5_another_player_cannot(self, qm_uow, user_uow, golf_course_uow):
        ana = await create_user(user_uow, unique_email("ana"))
        bea = await create_user(user_uow, unique_email("bea"))
        qm, _ = await _terminada(
            qm_uow, golf_course_uow, ana.id, QuickMatchParticipant.for_user(bea.id)
        )

        with pytest.raises(NotQuickMatchCreatorError):
            await _caso(qm_uow, user_uow, golf_course_uow, _Actividad()).execute(_pide(qm, bea.id))

    async def test_r6_a_stranger_is_told_it_does_not_exist(self, qm_uow, user_uow, golf_course_uow):
        ana = await create_user(user_uow, unique_email("ana"))
        qm, _ = await _terminada(qm_uow, golf_course_uow, ana.id)

        with pytest.raises(QuickMatchNotFoundError):
            await _caso(qm_uow, user_uow, golf_course_uow, _Actividad()).execute(
                _pide(qm, UserId(uuid4()))
            )

    async def test_r6_one_that_does_not_exist(self, qm_uow, user_uow, golf_course_uow):
        with pytest.raises(QuickMatchNotFoundError):
            await _caso(qm_uow, user_uow, golf_course_uow, _Actividad()).execute(
                ReopenQuickMatchRequestDTO(quick_match_id=uuid4(), requester_id=uuid4())
            )

    async def test_r7_another_player_who_trashed_it_is_told_it_does_not_exist(
        self, qm_uow, user_uow, golf_course_uow
    ):
        """Para quien la tiró ya no existe: 404, no 403 (revisión, 8 dic 2026)."""
        ana = await create_user(user_uow, unique_email("ana"))
        bea = await create_user(user_uow, unique_email("bea"))
        qm, _ = await _terminada(
            qm_uow, golf_course_uow, ana.id, QuickMatchParticipant.for_user(bea.id)
        )
        qm.hide_for(qm.participants[1].participant_id)

        with pytest.raises(QuickMatchNotFoundError):
            await _caso(qm_uow, user_uow, golf_course_uow, _Actividad()).execute(_pide(qm, bea.id))

    async def test_r7_the_creator_trashed_it(self, qm_uow, user_uow, golf_course_uow):
        ana = await create_user(user_uow, unique_email("ana"))
        bea = await create_user(user_uow, unique_email("bea"))
        qm, _ = await _terminada(
            qm_uow, golf_course_uow, ana.id, QuickMatchParticipant.for_user(bea.id)
        )
        qm.hide_for(qm.creator_participant_id)

        with pytest.raises(QuickMatchNotFoundError):
            await _caso(qm_uow, user_uow, golf_course_uow, _Actividad()).execute(_pide(qm, ana.id))


class TestWhoIsTold:
    async def test_a5_only_the_others_with_an_active_account(
        self, qm_uow, user_uow, golf_course_uow
    ):
        """
        Given: Ana (creadora), Bea, Carla (la tiró a la papelera), Dani (desactivado) y un
               invitado
        When: Ana la reabre
        Then: Se avisa solo a Bea; se retira lo de todos los que tienen cuenta
        """
        ana = await create_user(user_uow, unique_email("ana"))
        bea = await create_user(user_uow, unique_email("bea"))
        carla = await create_user(user_uow, unique_email("carla"))
        dani = await create_user(user_uow, unique_email("dani"))
        dani.deactivate()
        async with user_uow:
            await user_uow.users.save(dani)
        qm, campo = await _terminada(
            qm_uow,
            golf_course_uow,
            ana.id,
            QuickMatchParticipant.for_user(bea.id),
            QuickMatchParticipant.for_user(carla.id),
            QuickMatchParticipant.for_user(dani.id),
        )
        qm.hide_for(qm.participants[2].participant_id)
        actividad = _Actividad()

        await _caso(qm_uow, user_uow, golf_course_uow, actividad).execute(_pide(qm, ana.id))

        (reabierta,) = actividad.reabiertas
        assert reabierta.notified == (bea.id,)
        assert set(reabierta.players) == {ana.id, bea.id, carla.id, dani.id}
        assert reabierta.creator_id == ana.id
        assert reabierta.creator_name == ana.display_name
        assert reabierta.quick_match_id == str(qm.id.value)
        assert reabierta.golf_course_id == str(campo.id.value)
        assert reabierta.course_name == campo.name
        assert reabierta.reopened_at == AHORA

    async def test_a5_guests_are_not_told(self, qm_uow, user_uow, golf_course_uow):
        ana = await create_user(user_uow, unique_email("ana"))
        qm, _ = await _terminada(
            qm_uow,
            golf_course_uow,
            ana.id,
            QuickMatchParticipant.for_guest("Luis", "Gil", handicap=10.0),
        )
        actividad = _Actividad()

        await _caso(qm_uow, user_uow, golf_course_uow, actividad).execute(_pide(qm, ana.id))

        assert actividad.reabiertas[0].notified == ()
        assert actividad.reabiertas[0].players == (ana.id,)

    async def test_r10_if_activity_fails_the_failure_goes_up(
        self, qm_uow, user_uow, golf_course_uow
    ):
        """En la transacción de la reapertura: el fallo sale y quien la abrió la deshace."""
        ana = await create_user(user_uow, unique_email("ana"))
        qm, _ = await _terminada(qm_uow, golf_course_uow, ana.id)

        with pytest.raises(RuntimeError):
            await _caso(
                qm_uow, user_uow, golf_course_uow, _Actividad(falla=RuntimeError("caída"))
            ).execute(_pide(qm, ana.id))

        assert qm_uow.committed is False


class TestWhatTheResponseOffers:
    """D1: `can_reopen` es para quien pregunta; la ventana la decide el dominio."""

    async def _dto(self, qm, user_uow, quien, ahora):
        from src.modules.quick_match.application.mappers.quick_match_mapper import (
            QuickMatchDTOMapper,
        )

        return await QuickMatchDTOMapper.to_response_dto(
            qm, user_uow, requester_id=quien, now=ahora
        )

    async def test_d1_the_creator_inside_the_window(self, qm_uow, user_uow, golf_course_uow):
        ana = await create_user(user_uow, unique_email("ana"))
        bea = await create_user(user_uow, unique_email("bea"))
        qm, _ = await _terminada(
            qm_uow, golf_course_uow, ana.id, QuickMatchParticipant.for_user(bea.id)
        )

        del_creador = await self._dto(qm, user_uow, ana.id, AHORA)
        del_otro = await self._dto(qm, user_uow, bea.id, AHORA)
        tarde = await self._dto(qm, user_uow, ana.id, TERMINADA + timedelta(days=7, seconds=1))

        assert del_creador.can_reopen is True
        assert del_creador.finished_at.replace(tzinfo=None) == TERMINADA
        assert del_creador.reopen_until.replace(tzinfo=None) == TERMINADA + timedelta(days=7)
        assert del_creador.reopen_until.tzinfo is not None
        assert del_otro.can_reopen is False
        assert del_otro.reopen_until == del_creador.reopen_until
        assert tarde.can_reopen is False

    async def test_d1_not_once_the_creator_trashed_it(self, qm_uow, user_uow, golf_course_uow):
        ana = await create_user(user_uow, unique_email("ana"))
        qm, _ = await _terminada(qm_uow, golf_course_uow, ana.id)
        qm.hide_for(qm.creator_participant_id)

        assert (await self._dto(qm, user_uow, ana.id, AHORA)).can_reopen is False


class TestCanCancel:
    async def test_only_the_creator_and_not_once_reopened(self, qm_uow, user_uow, golf_course_uow):
        from src.modules.quick_match.application.mappers.quick_match_mapper import (
            QuickMatchDTOMapper,
        )

        ana = await create_user(user_uow, unique_email("ana"))
        bea = await create_user(user_uow, unique_email("bea"))
        qm, _ = await _terminada(
            qm_uow, golf_course_uow, ana.id, QuickMatchParticipant.for_user(bea.id), terminar=False
        )

        def dto(quien):
            return QuickMatchDTOMapper.to_response_dto(qm, user_uow, requester_id=quien, now=AHORA)

        assert (await dto(ana.id)).can_cancel is True
        assert (await dto(bea.id)).can_cancel is False
        assert (await dto(ana.id)).reopened_at is None
        qm.complete(TERMINADA)
        qm.reopen(AHORA)
        assert (await dto(ana.id)).can_cancel is False


class TestTheLimitInTheResponse:
    async def test_r13_can_reopen_is_false_once_the_limit_is_reached(
        self, qm_uow, user_uow, golf_course_uow
    ):
        from src.modules.quick_match.application.mappers.quick_match_mapper import (
            QuickMatchDTOMapper,
        )

        ana = await create_user(user_uow, unique_email("ana"))
        qm, _ = await _terminada(qm_uow, golf_course_uow, ana.id)
        cuando = TERMINADA
        dto = await QuickMatchDTOMapper.to_response_dto(
            qm, user_uow, requester_id=ana.id, now=cuando
        )
        assert (dto.can_reopen, dto.reopens_left) == (True, 3)
        for _ in range(3):
            qm.reopen(cuando)
            qm.complete(cuando)

        dto = await QuickMatchDTOMapper.to_response_dto(
            qm, user_uow, requester_id=ana.id, now=cuando
        )

        assert (dto.can_reopen, dto.reopens_left) == (False, 0)


class TestTheClock:
    async def test_r2_the_clock_is_read_after_the_lock(self, qm_uow, user_uow, golf_course_uow):
        """
        CodeRabbit: la hora se lee con la fila ya bloqueada. Si la ventana se cierra
        mientras se espera el candado, 409; y esa misma hora es la de la reapertura.
        """
        ana = await create_user(user_uow, unique_email("ana"))
        qm, _ = await _terminada(qm_uow, golf_course_uow, ana.id)
        dentro, fuera = TERMINADA + timedelta(days=7), TERMINADA + timedelta(days=7, seconds=1)
        estado = {"bloqueada": False}
        original = qm_uow.quick_matches.find_by_id_for_update

        async def bloquea(quick_match_id):
            estado["bloqueada"] = True
            return await original(quick_match_id)

        qm_uow.quick_matches.find_by_id_for_update = bloquea

        with pytest.raises(ReopenWindowClosedViolation):
            await ReopenQuickMatchUseCase(
                qm_uow,
                user_uow,
                golf_course_uow,
                _Actividad(),
                reloj=lambda: fuera if estado["bloqueada"] else dentro,
            ).execute(_pide(qm, ana.id))
