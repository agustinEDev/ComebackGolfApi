"""
El cierre de las partidas rápidas que nadie termina (Agustín, 23 oct 2026).

| Caso | Partida                                      | Resultado                                |
|------|----------------------------------------------|------------------------------------------|
| B1   | En juego con golpes, pasado su plazo         | COMPLETED y se publica en Actividad      |
|      | En juego, antes de su plazo                  | Sigue en juego                           |
| B6   | En juego sin ningún golpe                    | CANCELLED, sin publicar                  |
| B4   | PENDING del asistente de 24 h o más          | Se BORRA, con los enlaces de sus huecos  |
|      |                                              | anulados (ADR-067)                       |
| B4   | PENDING del asistente de menos de 24 h       | Sigue PENDING                            |
| B4b  | PENDING de otra vía, de 24 h / de 7 días     | Sigue PENDING / CANCELLED (no se borra)  |
| B12  | Cerrada más de 2 días después de su plazo    | COMPLETED sin publicar                   |
| B8   | Campo borrado o sin zona                     | Plazo en UTC                             |
|      | Ya terminada (o cerrada a mano entretanto)   | No se toca                               |
|      | Publicar falla                               | La partida queda cerrada y se sigue      |
| C1   | Reabierta sin golpes nuevos (o sin ninguno)  | COMPLETED (no CANCELLED) y se publica    |
| C2   | Reabierta: el plazo cuenta desde la reapertura | Antes de él, sigue en juego            |
| C3   | Reabierta, más de 2 días tarde de ese plazo  | COMPLETED y se publica igual (ya lo fue) |
| C4   | Se cancela o se termina                      | BADGE a cada jugador con cuenta (dec. 9) |
"""

import copy
import logging
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.quick_match.application.use_cases.close_expired_quick_matches_use_case import (
    CloseExpiredQuickMatchesUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.entities.quick_match_hole_score import QuickMatchHoleScore
from src.modules.quick_match.domain.value_objects.quick_match_hole_score_id import (
    QuickMatchHoleScoreId,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.match_format import MatchFormat
from tests.unit.modules.quick_match.conftest import create_golf_course

pytestmark = pytest.mark.asyncio

T = QuickMatchStatus
# Empezó el sábado 18 a las 7:00 UTC: en un campo sin zona se cierra el lunes 20
# a las 00:00 UTC
EMPEZO = datetime(2026, 10, 18, 7, 0)
PLAZO = datetime(2026, 10, 20, 0, 0)


class _Publicador:
    def __init__(self, falla: bool = False):
        self.publicadas: list[str] = []
        self.fechas: list[datetime | None] = []
        self._falla = falla

    async def publish(self, quick_match_id: str, published_at: datetime | None = None) -> int:
        self.publicadas.append(quick_match_id)
        self.fechas.append(published_at)
        if self._falla:
            raise RuntimeError("Actividad caída")
        return self.devuelve

    devuelve = 1


async def _partida(
    qm_uow,
    *,
    status=T.IN_PROGRESS,
    golpes: int = 1,
    created_at=EMPEZO,
    started_at=EMPEZO,
    golf_course_id=None,
):
    qm = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=UserId(uuid4()),
        golf_course_id=golf_course_id or GolfCourseId(uuid4()),
        match_format=MatchFormat.SINGLES,
    )
    qm.add_participant(QuickMatchParticipant.for_user(UserId(uuid4())))
    if status != T.PENDING:
        qm.start([qm.creator_participant_id])
    if status == T.COMPLETED:
        qm.complete()
    qm._created_at = created_at
    qm._started_at = started_at if status != T.PENDING else None
    async with qm_uow:
        await qm_uow.quick_matches.add(qm)
        for hoyo in range(1, golpes + 1):
            await qm_uow.quick_match_hole_scores.add(
                QuickMatchHoleScore(
                    id=QuickMatchHoleScoreId.generate(),
                    quick_match_id=qm.id,
                    hole_number=hoyo,
                    participant_id=qm.creator_participant_id,
                    score=4,
                    recorded_by_participant_id=qm.creator_participant_id,
                )
            )
    return qm


async def _cierra(qm_uow, golf_course_uow, ahora, publicador=None, buzon=None):
    publicador = publicador or _Publicador()
    resumen = await CloseExpiredQuickMatchesUseCase(
        qm_uow, golf_course_uow, publicador, reloj=lambda: ahora, buzon=buzon or _Buzon()
    ).execute()
    return resumen, publicador


class _Enlaces:
    def __init__(self):
        self.anulados: list = []

    async def bloquea_el_del_hueco(self, quick_match_id, participant_id):
        return None

    async def anula_el_del_hueco(self, quick_match_id, participant_id):
        self.anulados.append(participant_id)


class _Buzon:
    def __init__(self):
        self.tandas: list[list] = []

    async def encola(self, avisos):
        self.tandas.append(list(avisos))
        return len(avisos)

    async def traslada_origenes(self, de_a):
        return None


async def _estado(qm_uow, qm):
    async with qm_uow:
        return (await qm_uow.quick_matches.find_by_id(qm.id)).status


class TestInProgress:
    async def test_b1_with_strokes_it_completes_and_publishes(self, qm_uow, golf_course_uow):
        qm = await _partida(qm_uow)

        resumen, publicador = await _cierra(qm_uow, golf_course_uow, PLAZO)

        assert await _estado(qm_uow, qm) == T.COMPLETED
        assert publicador.publicadas == [str(qm.id.value)]
        assert (resumen.completed, resumen.cancelled, resumen.published) == (1, 0, 1)

    async def test_l5_it_is_published_on_the_day_it_was_played(self, qm_uow, golf_course_uow):
        """En Actividad, en su dia y no arriba con «ahora» (Agustin, 24 oct 2026)."""
        await _partida(qm_uow, created_at=EMPEZO - timedelta(days=2))

        _, publicador = await _cierra(qm_uow, golf_course_uow, PLAZO + timedelta(days=1))

        assert publicador.fechas == [EMPEZO]

    async def test_before_its_time_it_is_left_alone(self, qm_uow, golf_course_uow):
        qm = await _partida(qm_uow)

        resumen, publicador = await _cierra(qm_uow, golf_course_uow, PLAZO - timedelta(seconds=1))

        assert await _estado(qm_uow, qm) == T.IN_PROGRESS
        assert publicador.publicadas == []
        assert (resumen.completed, resumen.cancelled) == (0, 0)

    async def test_b6_without_strokes_it_is_cancelled(self, qm_uow, golf_course_uow):
        qm = await _partida(qm_uow, golpes=0)

        resumen, publicador = await _cierra(qm_uow, golf_course_uow, PLAZO)

        assert await _estado(qm_uow, qm) == T.CANCELLED
        assert publicador.publicadas == []
        assert resumen.cancelled == 1

    async def test_b12_more_than_two_days_late_it_is_not_published(self, qm_uow, golf_course_uow):
        qm = await _partida(qm_uow)

        resumen, publicador = await _cierra(
            qm_uow, golf_course_uow, PLAZO + timedelta(days=2, seconds=1)
        )

        assert await _estado(qm_uow, qm) == T.COMPLETED
        assert publicador.publicadas == []
        assert resumen.published == 0

    async def test_b12_two_days_late_it_is_still_published(self, qm_uow, golf_course_uow):
        await _partida(qm_uow)

        resumen, _ = await _cierra(qm_uow, golf_course_uow, PLAZO + timedelta(days=2))

        assert resumen.published == 1

    async def test_the_course_time_zone_decides(self, qm_uow, golf_course_uow):
        """En Madrid (+2 en octubre) el lunes 20 empieza a las 22:00 UTC del domingo."""
        campo = await create_golf_course(golf_course_uow, UserId(uuid4()))
        campo._timezone = "Europe/Madrid"
        async with golf_course_uow:
            await golf_course_uow.golf_courses.save(campo)
        qm = await _partida(qm_uow, golf_course_id=campo.id)

        await _cierra(qm_uow, golf_course_uow, datetime(2026, 10, 19, 22, 0))

        assert await _estado(qm_uow, qm) == T.COMPLETED

    async def test_publishing_failing_leaves_it_closed_and_goes_on(self, qm_uow, golf_course_uow):
        una = await _partida(qm_uow)
        otra = await _partida(qm_uow)

        _, publicador = await _cierra(qm_uow, golf_course_uow, PLAZO, _Publicador(falla=True))

        assert await _estado(qm_uow, una) == T.COMPLETED
        assert await _estado(qm_uow, otra) == T.COMPLETED
        assert len(publicador.publicadas) == 2


class TestPending:
    async def test_close_pending_after_24_hours_deleted_with_its_links(
        self, qm_uow, golf_course_uow
    ):
        """
        B4. Given una partida sin empezar de hace 24 h, con un hueco de WhatsApp
        When: pasa el cierre
        Then: se borra (no se cancela), con el enlace de su hueco anulado; nada se publica
        """
        from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
        from src.modules.quick_match.domain.value_objects.quick_match_participant import (
            QuickMatchParticipant,
        )

        qm = await _partida(qm_uow, status=T.PENDING, golpes=0)
        hueco = QuickMatchParticipant.for_guest(
            "Juan", None, tee_color=TeeColor.WHITE, reserved_for_link=True
        )
        async with qm_uow:
            guardada = await qm_uow.quick_matches.find_by_id(qm.id)
            # El rival, en su sitio: un hueco de WhatsApp
            rival = next(
                p
                for p in guardada.participants
                if p.participant_id != guardada.creator_participant_id
            )
            guardada.remove_participant(rival.participant_id, by_creator=True)
            guardada.add_participant(hueco)
            guardada._from_wizard = True
            await qm_uow.quick_matches.update(guardada)
        enlaces = _Enlaces()
        publicador = _Publicador()

        resumen = await CloseExpiredQuickMatchesUseCase(
            qm_uow,
            golf_course_uow,
            publicador,
            reloj=lambda: EMPEZO + timedelta(hours=24),
            buzon=_Buzon(),
            enlaces=enlaces,
        ).execute()

        async with qm_uow:
            assert await qm_uow.quick_matches.find_by_id(qm.id) is None
        assert enlaces.anulados == [hueco.participant_id.value]
        assert publicador.publicadas == []
        assert (resumen.deleted, resumen.cancelled) == (1, 0)

    async def test_close_pending_before_24_hours_waits(self, qm_uow, golf_course_uow):
        """
        B4. Given una partida del asistente sin empezar de hace casi 24 h
        When: pasa el cierre
        Then: sigue sin empezar
        """
        qm = await _partida(qm_uow, status=T.PENDING, golpes=0)
        async with qm_uow:
            (await qm_uow.quick_matches.find_by_id(qm.id))._from_wizard = True

        resumen, _ = await _cierra(
            qm_uow, golf_course_uow, EMPEZO + timedelta(hours=24, seconds=-1)
        )

        assert await _estado(qm_uow, qm) == T.PENDING
        assert resumen.deleted == 0

    @pytest.mark.parametrize(
        ("pasado", "esperado"), [(timedelta(hours=24), T.PENDING), (timedelta(days=7), T.CANCELLED)]
    )
    async def test_close_pending_not_from_wizard_keeps_seven_day_rule(
        self, qm_uow, golf_course_uow, pasado, esperado
    ):
        """
        B4b. Given una partida sin empezar creada por otra vía (no el asistente)
        When: pasa el cierre a las 24 h, y a los 7 días
        Then: a las 24 h sigue; a los 7 días se cancela, sin borrarse
        """
        qm = await _partida(qm_uow, status=T.PENDING, golpes=0)

        resumen, _ = await _cierra(qm_uow, golf_course_uow, EMPEZO + pasado)

        assert await _estado(qm_uow, qm) == esperado
        assert resumen.deleted == 0


class TestTheFinishedOnes:
    async def test_a_finished_one_is_not_touched(self, qm_uow, golf_course_uow):
        qm = await _partida(qm_uow, status=T.COMPLETED)

        resumen, publicador = await _cierra(qm_uow, golf_course_uow, PLAZO + timedelta(days=30))

        assert await _estado(qm_uow, qm) == T.COMPLETED
        assert publicador.publicadas == []
        assert (resumen.completed, resumen.cancelled) == (0, 0)

    async def test_one_finished_by_hand_meanwhile_is_not_touched(
        self, qm_uow, golf_course_uow, caplog
    ):
        """La lista se lee antes; al cerrar cada una se vuelve a mirar, bloqueada."""
        qm = await _partida(qm_uow)
        caso = CloseExpiredQuickMatchesUseCase(
            qm_uow, golf_course_uow, _Publicador(), reloj=lambda: PLAZO
        )
        abiertas = qm_uow.quick_matches.list_open

        async def y_la_termina_el_creador():
            # Lo leído es una foto: la partida guardada cambia después
            lista = [copy.deepcopy(p) for p in await abiertas()]
            stored = await qm_uow.quick_matches.find_by_id(qm.id)
            stored.complete()
            return lista

        qm_uow.quick_matches.list_open = y_la_termina_el_creador

        with caplog.at_level(logging.WARNING):
            resumen = await caso.execute()

        assert (resumen.completed, resumen.cancelled) == (0, 0)
        assert await _estado(qm_uow, qm) == T.COMPLETED
        # Se salta sin intentarlo, no porque cerrarla fallara
        assert "Could not close" not in caplog.text


class TestTheRaces:
    async def test_one_started_meanwhile_is_judged_by_its_new_deadline(
        self, qm_uow, golf_course_uow
    ):
        """
        Hallazgo 3 del revisor: leída PENDING y vencida, el creador la empieza
        mientras la vuelta va por otras. Bloqueada ya está en juego, sin golpes
        y con el plazo de mañana: no se cancela.
        """
        qm = await _partida(qm_uow, status=T.PENDING, golpes=0)
        ahora = EMPEZO + timedelta(days=7)
        abiertas = qm_uow.quick_matches.list_open

        async def y_la_empieza_el_creador():
            lista = [copy.deepcopy(p) for p in await abiertas()]
            stored = await qm_uow.quick_matches.find_by_id(qm.id)
            stored.start([stored.creator_participant_id])
            stored._started_at = ahora
            return lista

        qm_uow.quick_matches.list_open = y_la_empieza_el_creador

        resumen, _ = await _cierra(qm_uow, golf_course_uow, ahora)

        assert await _estado(qm_uow, qm) == T.IN_PROGRESS
        assert resumen.cancelled == 0


class TestWhatIsCounted:
    async def test_published_counts_only_what_activity_took(self, qm_uow, golf_course_uow):
        """El publicador se traga sus fallos y devuelve cuántos publicó: con 0 no cuenta."""
        await _partida(qm_uow)
        publicador = _Publicador()
        publicador.devuelve = 0

        resumen, _ = await _cierra(qm_uow, golf_course_uow, PLAZO, publicador)

        assert (resumen.completed, resumen.published) == (1, 0)


# Reabierta el jueves 22 a las 10:00 UTC: en un campo sin zona se cierra el sábado 24 a
# las 00:00 UTC
REABIERTA = datetime(2026, 10, 22, 10, 0)
PLAZO_DE_LA_REABIERTA = datetime(2026, 10, 24, 0, 0)


async def _reabierta(qm_uow, golpes: int):
    qm = await _partida(qm_uow, golpes=golpes)
    stored = await qm_uow.quick_matches.find_by_id(qm.id)
    stored.complete(REABIERTA - timedelta(days=1))
    stored.reopen(REABIERTA)
    return qm


class TestReopened:
    @pytest.mark.parametrize("golpes", [0, 1])
    async def test_c1_without_new_strokes_it_completes_again(self, qm_uow, golf_course_uow, golpes):
        """Decisión 4 del dueño: vuelve a terminada (no se cancela) y se publica."""
        qm = await _reabierta(qm_uow, golpes)

        resumen, publicador = await _cierra(qm_uow, golf_course_uow, PLAZO_DE_LA_REABIERTA)

        assert await _estado(qm_uow, qm) == T.COMPLETED
        assert publicador.publicadas == [str(qm.id.value)]
        # Sale el día que se jugó, no el de la reapertura
        assert publicador.fechas == [EMPEZO]
        assert (resumen.completed, resumen.cancelled) == (1, 0)
        assert (await qm_uow.quick_matches.find_by_id(qm.id)).finished_at == PLAZO_DE_LA_REABIERTA

    async def test_c2_its_deadline_counts_from_the_reopening(self, qm_uow, golf_course_uow):
        qm = await _reabierta(qm_uow, 1)

        await _cierra(qm_uow, golf_course_uow, PLAZO_DE_LA_REABIERTA - timedelta(seconds=1))

        assert await _estado(qm_uow, qm) == T.IN_PROGRESS

    async def test_c3_more_than_two_days_late_it_is_still_published(self, qm_uow, golf_course_uow):
        """
        /code-review: lo suyo ya fue público antes de reabrirla; si el cierre llega tarde
        y no se publica, sus resultados y logros se pierden para siempre. Una reabierta se
        vuelve a publicar siempre, con su fecha de juego.
        """
        qm = await _reabierta(qm_uow, 1)

        _, publicador = await _cierra(
            qm_uow, golf_course_uow, PLAZO_DE_LA_REABIERTA + timedelta(days=30)
        )

        assert await _estado(qm_uow, qm) == T.COMPLETED
        assert publicador.publicadas == [str(qm.id.value)]
        assert publicador.fechas == [EMPEZO]


class TestTheBadge:
    """Decisión 9 del dueño: el número cambia al cerrarse, publique o no."""

    async def test_c4_cancelling_badges_every_player(self, qm_uow, golf_course_uow):
        qm = await _partida(qm_uow, golpes=0)
        buzon = _Buzon()

        await _cierra(qm_uow, golf_course_uow, PLAZO, buzon=buzon)

        (tanda,) = buzon.tandas
        assert {a.user_id for a in tanda} == {p.user_id for p in qm.participants}
        assert all(a.actor_id is None and a.reason is None for a in tanda)

    async def test_c4_completing_badges_every_player(self, qm_uow, golf_course_uow):
        qm = await _partida(qm_uow, golpes=1)
        buzon = _Buzon()

        await _cierra(qm_uow, golf_course_uow, PLAZO, buzon=buzon)

        (tanda,) = buzon.tandas
        assert {a.user_id for a in tanda} == {p.user_id for p in qm.participants}

    async def test_c4_nothing_when_nothing_closes(self, qm_uow, golf_course_uow):
        await _partida(qm_uow, golpes=1)
        buzon = _Buzon()

        await _cierra(qm_uow, golf_course_uow, PLAZO - timedelta(seconds=1), buzon=buzon)

        assert buzon.tandas == []
