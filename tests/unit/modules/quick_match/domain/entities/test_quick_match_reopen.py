"""
Reabrir una partida rápida terminada (API #146, ADR-065).

| Caso | Partida                                       | Resultado                                  |
|------|-----------------------------------------------|--------------------------------------------|
| R1   | Terminada hace 3 días                         | IN_PROGRESS, sin fin, `reopened_at` = ahora |
| R2   | Justo a las 7x24 h de terminarla              | Se reabre (el plazo es inclusivo)          |
| R2   | Un segundo después                            | REOPEN_WINDOW_CLOSED                       |
| R3   | Terminada antes de guardar el fin (sin fecha) | REOPEN_WINDOW_CLOSED                       |
| R4   | En juego, pendiente o cancelada               | QUICK_MATCH_NOT_COMPLETED                  |
| R12  | Reabierta: cancelarla                         | REOPENED_QUICK_MATCH_CANNOT_BE_CANCELLED    |
| R9   | Reabierta                                     | `started_at` y `played_at`, intactos       |
|      | Terminada otra vez                            | Fin nuevo: los 7 días cuentan desde el último |
|      | `start()` sobre una terminada                 | Sigue sin poder: no es una transición general |
"""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.quick_match.domain.entities.quick_match import REOPEN_WINDOW, QuickMatch
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    InvalidQuickMatchStatusViolation,
    QuickMatchNotCompletedViolation,
    ReopenedQuickMatchCannotBeCancelledViolation,
    ReopenWindowClosedViolation,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.match_format import MatchFormat

TERMINADA = datetime(2026, 12, 6, 12, 0)


def _en_juego() -> QuickMatch:
    qm = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=UserId(uuid4()),
        golf_course_id=GolfCourseId(uuid4()),
        match_format=MatchFormat.SINGLES,
    )
    qm.add_participant(QuickMatchParticipant.for_user(UserId(uuid4())))
    qm.start([qm.creator_participant_id])
    return qm


def _terminada(cuando: datetime = TERMINADA) -> QuickMatch:
    qm = _en_juego()
    qm.complete(cuando)
    return qm


class TestFinishing:
    def test_complete_keeps_when_it_finished(self):
        qm = _terminada()

        assert qm.finished_at == TERMINADA
        assert qm.reopen_deadline == TERMINADA + timedelta(days=7)

    def test_the_window_is_seven_times_twenty_four_hours(self):
        assert timedelta(hours=7 * 24) == REOPEN_WINDOW

    def test_cancelling_leaves_no_finish(self):
        qm = _en_juego()
        qm.cancel()

        assert qm.finished_at is None
        assert qm.reopen_deadline is None


class TestReopening:
    def test_r1_inside_the_window_it_goes_back_to_play(self):
        qm = _terminada()
        ahora = TERMINADA + timedelta(days=3)

        qm.reopen(ahora)

        assert qm.status == QuickMatchStatus.IN_PROGRESS
        assert qm.finished_at is None
        assert qm.reopened_at == ahora
        assert qm.updated_at == ahora

    def test_r2_exactly_at_the_deadline_it_still_reopens(self):
        qm = _terminada()

        qm.reopen(TERMINADA + REOPEN_WINDOW)

        assert qm.status == QuickMatchStatus.IN_PROGRESS

    def test_r2_one_second_later_the_window_is_closed(self):
        qm = _terminada()

        with pytest.raises(ReopenWindowClosedViolation) as error:
            qm.reopen(TERMINADA + REOPEN_WINDOW + timedelta(seconds=1))

        assert error.value.error_code == "REOPEN_WINDOW_CLOSED"
        assert qm.status == QuickMatchStatus.COMPLETED

    def test_r3_finished_before_its_end_was_kept(self):
        """Terminadas antes de la función y de hace más de una semana: sin fecha, sin ventana."""
        qm = _terminada()
        qm._finished_at = None

        assert qm.reopen_deadline is None
        assert not qm.can_be_reopened_at(TERMINADA)
        with pytest.raises(ReopenWindowClosedViolation):
            qm.reopen(TERMINADA)

    @pytest.mark.parametrize("estado", ["IN_PROGRESS", "PENDING", "CANCELLED"])
    def test_r4_only_a_completed_one(self, estado):
        if estado == "PENDING":
            qm = QuickMatch.create(
                id=QuickMatchId.generate(),
                creator_id=UserId(uuid4()),
                golf_course_id=GolfCourseId(uuid4()),
                match_format=MatchFormat.SINGLES,
            )
        else:
            qm = _en_juego()
            if estado == "CANCELLED":
                qm.cancel()

        with pytest.raises(QuickMatchNotCompletedViolation) as error:
            qm.reopen(TERMINADA)

        assert error.value.error_code == "QUICK_MATCH_NOT_COMPLETED"
        # Es un estado que no vale: el 409 de siempre la reconoce como tal
        assert isinstance(error.value, InvalidQuickMatchStatusViolation)

    def test_r9_when_it_was_played_does_not_move(self):
        qm = _terminada()
        empezo = qm.started_at
        jugada = qm.played_at

        qm.reopen(TERMINADA + timedelta(hours=1))

        assert qm.started_at == empezo
        assert qm.played_at == jugada

    def test_r9_the_stats_exclusion_marks_survive(self):
        qm = _terminada()
        rival = qm.participants[1].participant_id
        qm.exclude_from_stats_for(rival)

        qm.reopen(TERMINADA + timedelta(hours=1))

        assert qm.is_stats_excluded_for(rival)

    def test_the_seven_days_count_from_the_last_finish(self):
        qm = _terminada()
        qm.reopen(TERMINADA + timedelta(days=6))
        otra_vez = TERMINADA + timedelta(days=6, hours=2)

        qm.complete(otra_vez)

        assert qm.finished_at == otra_vez
        assert qm.can_be_reopened_at(otra_vez + timedelta(days=7))
        # Cuándo se reabrió se queda: lo usa el cierre automático
        assert qm.reopened_at == TERMINADA + timedelta(days=6)

    def test_start_still_cannot_restart_a_finished_one(self):
        qm = _terminada()

        with pytest.raises(InvalidQuickMatchStatusViolation):
            qm.start([qm.creator_participant_id])

    def test_can_be_reopened_only_when_completed(self):
        qm = _terminada()
        qm.reopen(TERMINADA)

        assert not qm.can_be_reopened_at(TERMINADA)


class TestTheVersion:
    """P1/P2: quien leyó la partida terminada publica solo si sigue con ese fin."""

    def test_same_finish(self):
        assert _terminada().is_still_finished_as(TERMINADA)

    def test_reopened_meanwhile(self):
        qm = _terminada()
        qm.reopen(TERMINADA + timedelta(hours=1))

        assert not qm.is_still_finished_as(TERMINADA)

    def test_finished_again_meanwhile(self):
        qm = _terminada()
        qm.reopen(TERMINADA + timedelta(hours=1))
        qm.complete(TERMINADA + timedelta(hours=2))

        assert not qm.is_still_finished_as(TERMINADA)
        assert qm.is_still_finished_as(TERMINADA + timedelta(hours=2))


class TestCancelling:
    """R12 (decisión del dueño, 8 dic 2026): una reabierta no se cancela; se termina."""

    def test_r12_a_reopened_match_cannot_be_cancelled(self):
        qm = _terminada()
        qm.reopen(TERMINADA + timedelta(hours=1))

        with pytest.raises(ReopenedQuickMatchCannotBeCancelledViolation) as error:
            qm.cancel()

        assert error.value.error_code == "REOPENED_QUICK_MATCH_CANNOT_BE_CANCELLED"
        assert qm.status == QuickMatchStatus.IN_PROGRESS

    def test_r12_finishing_it_restores_it(self):
        qm = _terminada()
        qm.reopen(TERMINADA + timedelta(hours=1))

        qm.complete(TERMINADA + timedelta(hours=2))

        assert qm.status == QuickMatchStatus.COMPLETED

    def test_r12_one_never_reopened_is_still_cancelled(self):
        qm = _en_juego()

        qm.cancel()

        assert qm.status == QuickMatchStatus.CANCELLED
