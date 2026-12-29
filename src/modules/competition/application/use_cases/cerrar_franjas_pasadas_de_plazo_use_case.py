"""
Caso de Uso: Cerrar las partidas de stroke play que nadie terminó (28 dic 2026).

Lo lanza un proceso cada hora, no una petición. Nació de un Stableford que el
organizador no podía completar: tres jugadores, con los 18 hoyos validados, no
pulsaron «Entregar», y la competición no se termina con una partida sin acabar.

Decidido con Agustín, como la partida rápida:

- **Plazo:** al acabar el día siguiente a la jornada, a la hora del campo
  (`cierre_de_la_franja`); sin zona, UTC. Cada franja, el suyo.
- **Qué hace:** lo mismo que el organizador al cerrar la franja (P3). Tarjeta
  con los 18 hoyos validados, entregada; a medias, retirado; sin ningún golpe,
  no presentado. Las ya cerradas y las partidas acabadas no se tocan.
- **Solo con la competición en juego y algo jugado** (algún golpe anotado, o
  alguien marcado como que jugó). Donde nadie ha jugado —aplazada sin mover la fecha,
  aunque el organizador la pusiera en juego a mano— no se toca nada:
  quedarían todos no presentados y solo se podría cancelar. Con el torneo en
  juego, una partida que no salió sí se cierra, con todos no presentados.
  Cancelada, terminada o reabierta, nada.
- **Margen de 24 horas:** una partida tocada hace menos de un día (reabierta,
  corregida) descansa; el organizador que reabre una tarjeta pasado el plazo
  tiene ese día para corregirla. Después vuelve a cerrarse sola.
- **La competición no se termina sola:** «Completar» sigue siendo del organizador.
- Sin avisos: solo el número del icono de los jugadores.

Cada franja se cierra en su propia transacción, con la competición bloqueada
antes que sus partidas (como reabrir una tarjeta o terminar la competición) y el
plazo mirado otra vez sobre lo releído. Un fallo en una no para las demás.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from src.modules.competition.application.ports.competition_timezone import ICompetitionTimezone
from src.modules.competition.application.services.cierre_de_la_franja import (
    cerrar_las_partidas_sin_acabar,
)
from src.modules.competition.application.services.numero_del_icono import (
    jugadores_de,
    numeros_de,
)
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.policies.cierre_de_la_franja import ha_vencido
from src.modules.competition.domain.policies.enrollment_deadline import en_utc
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.shared.domain.services.instante_utc import ahora_en_utc

logger = logging.getLogger(__name__)

# El plazo es la medianoche de dos días después de la jornada; en la zona más
# adelantada (UTC+14) eso son las 10:00 UTC del día siguiente. Una jornada de hoy
# (UTC) o posterior no ha podido vencer en ninguna zona, y ni se lee
DIAS_DE_MARGEN_DE_LA_ZONA = timedelta(days=1)


@dataclass(frozen=True)
class ClosedTeeWindows:
    """Lo que hizo una vuelta."""

    windows: int = 0
    groups: int = 0
    failed: int = 0


class CerrarFranjasPasadasDePlazoUseCase:
    """Cierra las partidas sin acabar de las franjas cuyo plazo ya pasó."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        zonas: ICompetitionTimezone,
        reloj: Callable[[], datetime] = ahora_en_utc,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
        fallos_conocidos: set[RoundId] | None = None,
    ):
        """
        Args:
            uow: Para leer las candidatas y cerrar cada una
            zonas: La zona del campo de cada franja
            reloj: La hora de la vuelta
            buzon: El número del icono, en la misma transacción que el cierre (ADR-063)
            fallos_conocidos: Las que ya fallaron en otra vuelta de este
                proceso: su traza ya está en el registro
        """
        self._uow = uow
        self._zonas = zonas
        self._reloj = reloj
        self._buzon = buzon
        self._fallos = fallos_conocidos if fallos_conocidos is not None else set()

    async def execute(self) -> ClosedTeeWindows:
        ahora = self._reloj()
        async with self._uow:
            # Los ids y no las entidades: el rollback de una que falla caduca
            # todo lo cargado en la sesión
            candidatas = await self._uow.partidas.franjas_sin_acabar(
                en_utc(ahora).date() - DIAS_DE_MARGEN_DE_LA_ZONA
            )
        # Lo que ya no es candidata no vuelve a fallar: se olvida, y así el
        # conjunto no crece
        self._fallos.intersection_update(candidatas)

        windows = groups = failed = 0
        for round_id in candidatas:
            try:
                cerradas = await self._una(round_id, ahora)
            except Exception:
                self._fallo(round_id)
                failed += 1
                continue
            self._fallos.discard(round_id)
            if cerradas:
                windows += 1
                groups += cerradas
        return ClosedTeeWindows(windows, groups, failed)

    async def _una(self, round_id: RoundId, ahora: datetime) -> int:
        """Cierra las partidas sin acabar de la franja, si le toca. Devuelve cuántas."""
        async with self._uow:
            franja = await self._uow.rounds.find_by_id(round_id)
            # Antes de bloquear nada: casi todas las candidatas aún no han vencido
            if franja is None or not await self._vencida(franja, ahora):
                return 0
            competicion = await self._uow.competitions.find_by_id_for_update(franja.competition_id)
            # Solo con el torneo ya en juego: si nadie ha anotado nada (aplazado sin
            # mover la fecha), cerrarlo dejaría a todos no presentados y sin arreglo
            if competicion is None or competicion.status is not CompetitionStatus.IN_PROGRESS:
                return 0
            # Con la competición ya bloqueada, otra vez: el organizador ha
            # podido mover la jornada entre medias, y entonces ya no le toca
            franja = await self._uow.rounds.find_by_id_fresh(round_id)
            if franja is None or not await self._vencida(franja, ahora):
                return 0
            # Y con algo jugado de verdad: el organizador puede poner la competición en
            # juego a mano sin que nadie anote. El estado de la partida no vale de
            # prueba, que cerrar una franja vacía a mano también lo cambia (CodeRabbit)
            if not await self._se_ha_jugado(competicion.id):
                return 0
            _, cerradas = await cerrar_las_partidas_sin_acabar(self._uow, franja.id, ahora)
            # Las partidas que cierra dejan de estar por anotar: sus jugadores, de una vez
            await self._buzon.encola(numeros_de(jugadores_de(cerradas)))
            return len(cerradas)

    async def _se_ha_jugado(self, competition_id: CompetitionId) -> bool:
        """Si en la competición hay algún golpe anotado o alguien marcado como que jugó."""
        # Apuntado de verdad: un hoyo borrado deja su fila, vacía (/code-review)
        golpes = await self._uow.golpes_de_partida.de_la_competicion(competition_id)
        if any(golpe.apuntado for golpe in golpes):
            return True
        return any(p.jugaron for p in await self._uow.partidas.de_la_competicion(competition_id))

    async def _vencida(self, franja: Round, ahora: datetime) -> bool:
        zona = await self._zonas.for_course(franja.golf_course_id)
        return ha_vencido(franja.round_date, zona, ahora)

    def _fallo(self, round_id: RoundId) -> None:
        """
        La traza, la primera vez que falla en este proceso, como ERROR para que
        llegue a Sentry; después, en DEBUG: se reintenta cada hora y repetir el
        error cada hora no dice nada nuevo. Tras un reinicio, otra vez una.
        """
        if round_id in self._fallos:
            logger.debug("Still cannot close the tee groups of %s", round_id, exc_info=True)
            return
        self._fallos.add(round_id)
        logger.exception("Could not close the tee groups of %s; will retry every hour", round_id)
