"""
Caso de Uso: Cerrar las partidas rápidas que nadie termina (Agustín, 23 oct 2026).

Lo lanza un proceso periódico, no una petición. Cada partida pasado su plazo
(`quick_match_closing`):

- En juego con algún golpe (una raya también) -> COMPLETED con lo anotado,
  como si la finalizara el creador: se publican sus logros y su resultado,
  salvo que se cierre más de 2 días tarde (una reabierta, siempre: ya fue pública).
- En juego sin ningún golpe, o sin empezar -> CANCELLED: no hay nada que contar.
- Sin empezar y guardada por el asistente (`from_wizard`), a las 24 h -> se BORRA con sus
  sitios, y sus enlaces quedan anulados (ADR-067, 15 dic 2026).
- Reabierta (API #146) -> COMPLETED siempre, tenga o no golpes nuevos: ya terminó una
  vez (decisión 4 del dueño). Su plazo cuenta desde la reapertura.

Al cerrarse cambia el número del icono de cada jugador con cuenta (una partida menos en
juego): su BADGE va en la transacción del cierre, publique o no (decisión 9).

Cada partida se cierra en su propia transacción y bloqueada, mirando otra vez
su estado: si el creador la terminó mientras tanto, no se toca. Un fallo en una
no para las demás.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.quick_match.application.ports.enlaces_de_los_huecos_interface import (
    SIN_ENLACES,
    IEnlacesDeLosHuecos,
)
from src.modules.quick_match.application.ports.quick_match_activity_interface import (
    SIN_ACTIVIDAD,
    QuickMatchActivityInterface,
)
from src.modules.quick_match.application.ports.round_achievements_publisher_interface import (
    RoundAchievementsPublisherInterface,
)
from src.modules.quick_match.application.services.borrado_de_la_pendiente import (
    borra_la_pendiente,
)
from src.modules.quick_match.application.services.numero_del_icono import numeros_de_la_partida
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.services.quick_match_closing import (
    closes_at,
    publishes_when_closed,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ClosedQuickMatches:
    """Lo que hizo una pasada."""

    completed: int = 0
    cancelled: int = 0
    published: int = 0
    deleted: int = 0


class CloseExpiredQuickMatchesUseCase:
    """Cierra las partidas rápidas abiertas cuyo plazo ya pasó."""

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        golf_course_uow: GolfCourseUnitOfWorkInterface,
        achievements: RoundAchievementsPublisherInterface | None = None,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
        enlaces: IEnlacesDeLosHuecos = SIN_ENLACES,
        actividad: QuickMatchActivityInterface = SIN_ACTIVIDAD,
    ):
        self._uow = uow
        # Y lo que dejó en Actividad, como el borrado de la papelera
        self._actividad = actividad
        # Al borrar una sin empezar, se anulan los enlaces de sus huecos (ADR-067)
        self._enlaces = enlaces
        # Sobre la sesión de `uow`: el número, en la transacción del cierre (ADR-063)
        self._buzon = buzon
        self._golf_course_uow = golf_course_uow
        self._achievements = achievements
        self._reloj = reloj

    async def execute(self) -> ClosedQuickMatches:
        ahora = self._reloj()
        async with self._uow:
            # Valores sueltos y no las entidades: si una partida falla, el
            # rollback caduca todo lo cargado en la sesión, y leerlo después
            # reventaba la vuelta entera
            abiertas = [_Abierta.de(p) for p in await self._uow.quick_matches.list_open()]
        if not abiertas:
            return ClosedQuickMatches()
        zonas = await self._zonas(abiertas)

        completed = cancelled = published = deleted = 0
        for abierta in abiertas:
            zona = zonas.get(abierta.golf_course_id)
            try:
                if not _vencida(abierta, zona, ahora):
                    continue
                if abierta.status == QuickMatchStatus.PENDING and abierta.from_wizard:
                    deleted += await self._borra(abierta.id, ahora)
                    continue
                cerrada = await self._cierra(abierta.id, zona, ahora)
            except Exception:
                logger.exception("Could not close quick match %s", abierta.id)
                continue
            if cerrada is None:
                continue
            estado, plazo, jugada = cerrada
            if estado == QuickMatchStatus.CANCELLED:
                cancelled += 1
                continue
            completed += 1
            # Una reabierta se vuelve a publicar SIEMPRE: lo suyo ya fue público, y si no
            # se publica se pierden sus resultados y logros (/code-review, API #146)
            publica = abierta.reopened_at is not None or publishes_when_closed(plazo, ahora)
            if publica and await self._publica(abierta.id, jugada):
                published += 1
        return ClosedQuickMatches(completed, cancelled, published, deleted)

    async def _zonas(self, abiertas: list["_Abierta"]) -> dict[GolfCourseId, str | None]:
        """La zona horaria de cada campo; sin campo (borrado) no hay, y se usa UTC."""
        ids = list({a.golf_course_id for a in abiertas})
        async with self._golf_course_uow:
            campos = await self._golf_course_uow.golf_courses.find_by_ids(ids)
        return {campo.id: campo.timezone for campo in campos}

    async def _borra(self, quick_match_id: QuickMatchId, ahora: datetime) -> int:
        """
        Una sin empezar vencida: se borra con sus enlaces (`borra_la_pendiente`), si con su
        fila bloqueada sigue sin empezar (el creador pudo iniciarla entre medias). 1 si la
        borró.
        """

        def se_borra(leida: QuickMatch | None) -> bool:
            return (
                leida is not None
                and leida.from_wizard
                and _vencida(_Abierta.de(leida), None, ahora)
            )

        borrada = await borra_la_pendiente(
            self._uow, self._enlaces, self._buzon, self._actividad, quick_match_id, se_borra
        )
        return 1 if borrada is not None else 0

    async def _cierra(
        self, quick_match_id: QuickMatchId, zona: str | None, ahora: datetime
    ) -> tuple[QuickMatchStatus, datetime, datetime] | None:
        """
        La cierra si sigue abierta y vencida; devuelve cómo queda, su plazo y
        cuándo se jugó, o None si no la tocó. El plazo se vuelve a mirar con la fila bloqueada:
        leída PENDING y vencida, puede haberla empezado el creador entretanto.
        """
        async with self._uow:
            actual = await self._uow.quick_matches.find_by_id_for_update(quick_match_id)
            if actual is None:
                return None
            plazo = _plazo(_Abierta.de(actual), zona)
            if plazo is None or ahora < plazo:
                return None
            # Una reabierta ya terminó una vez: vuelve a terminada aunque no tenga golpes
            termina = actual.status.is_in_progress() and (
                actual.reopened_at is not None
                or bool(await self._uow.quick_match_hole_scores.find_by_match(actual.id))
            )
            if termina:
                actual.complete(ahora)
            else:
                actual.cancel()
            await self._uow.quick_matches.update(actual)
            await self._buzon.encola(numeros_de_la_partida(actual))
            return actual.status, plazo, actual.played_at

    async def _publica(self, quick_match_id: QuickMatchId, jugada: datetime) -> bool:
        """
        Sus logros y su resultado en Actividad, sin que un fallo tumbe el cierre.
        Cuenta si publicó algo: el publicador se traga sus propios fallos. Salen
        el día que se jugó, no arriba con «ahora» (Agustín, 24 oct 2026).
        """
        if self._achievements is None:
            return False
        try:
            return await self._achievements.publish(str(quick_match_id.value), jugada) > 0
        except Exception:
            logger.warning(
                "Could not publish quick match %s closed on its own", quick_match_id, exc_info=True
            )
            return False


@dataclass(frozen=True)
class _Abierta:
    """Lo que hace falta de una partida abierta para saber si vence."""

    id: QuickMatchId
    status: QuickMatchStatus
    created_at: datetime
    started_at: datetime | None
    golf_course_id: GolfCourseId
    reopened_at: datetime | None
    from_wizard: bool = False

    @classmethod
    def de(cls, partida: QuickMatch) -> "_Abierta":
        return cls(
            partida.id,
            partida.status,
            partida.created_at,
            partida.started_at,
            partida.golf_course_id,
            partida.reopened_at,
            partida.from_wizard,
        )


def _plazo(abierta: _Abierta, zona: str | None) -> datetime | None:
    return closes_at(
        status=abierta.status,
        created_at=abierta.created_at,
        started_at=abierta.started_at,
        timezone=zona,
        reopened_at=abierta.reopened_at,
        from_wizard=abierta.from_wizard,
    )


def _vencida(abierta: _Abierta, zona: str | None, ahora: datetime) -> bool:
    plazo = _plazo(abierta, zona)
    return plazo is not None and ahora >= plazo
