"""
El aviso silencioso de las aperturas de la anotación (ADR-063, decisión del 4 dic 2026).

Cuando llega la hora de una ronda (la de su sesión en la zona del campo, o su primera
salida en stroke play: `ScoringOpeningService`), sus partidos y partidas pasan a contar
en el número del icono de sus jugadores sin que nadie haya escrito nada. Esta vuelta lo
avisa en silencio (BADGE), **una vez por apertura**: la marca y los avisos van en la
misma transacción, y la marca es única (con varios procesos, o tras un reinicio, la
segunda no avisa).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from src.modules.competition.application.ports.aperturas_avisadas_port import (
    IAperturasAvisadas,
)
from src.modules.competition.application.ports.competition_timezone import ICompetitionTimezone
from src.modules.competition.application.services.numero_del_icono import (
    grupos_de_la_ronda,
    jugadores_de,
    numeros_de,
)
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.services.scoring_opening_service import (
    ScoringOpeningService,
)
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

# Las marcas de hace más de una semana ya no evitan nada
CONSERVA_LAS_MARCAS = timedelta(days=7)


@dataclass
class ResumenDeLasAperturas:
    """Cuentas de una vuelta, para el log."""

    aperturas: int = 0
    jugadores: int = 0
    # Los avisados por invitaciones que caducaron (la misma tarea)
    invitados: int = 0


class AvisaDeLasAperturas:
    """Una vuelta: las rondas que ya abrieron hoy y aún no se avisaron."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        aperturas: IAperturasAvisadas,
        zonas: ICompetitionTimezone,
        buzon: IBuzonDeAvisos,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._uow = uow
        self._aperturas = aperturas
        self._zonas = zonas
        self._buzon = buzon
        self._reloj = reloj

    async def execute(self) -> ResumenDeLasAperturas:
        """Avisa las aperturas que tocan, cada una en su marca y con sus avisos."""
        ahora = self._reloj()
        ahora_con_zona = ahora.replace(tzinfo=UTC)
        resumen = ResumenDeLasAperturas()
        avisados: set[UserId] = set()
        async with self._uow:
            # Un día a cada lado: en la zona del campo, «hoy» puede ser otra fecha en UTC
            rondas = await self._aperturas.rondas_entre(
                ahora.date() - timedelta(days=1), ahora.date() + timedelta(days=1)
            )
            zonas = await self._zonas.for_courses(list({r.golf_course_id for r in rondas}))
            candidatas: dict[tuple[RoundId, datetime], Round] = {}
            for ronda in rondas:
                zona = zonas.get(ronda.golf_course_id)
                if not ScoringOpeningService.is_open_today(
                    ronda.round_date,
                    ronda.session_type,
                    ronda.hoja_de_salidas,
                    zona,
                    ahora_con_zona,
                ):
                    continue
                abre = ScoringOpeningService.opens_at_for_round(
                    ronda.round_date, ronda.session_type, ronda.hoja_de_salidas, zona
                )
                if abre is None:  # is_open_today ya lo descarta; es para el tipo
                    continue
                candidatas[(ronda.id, abre.astimezone(UTC).replace(tzinfo=None))] = ronda
            # Las marcas de todas en una sentencia: solo se avisan las que entran ahora
            nuevas = await self._aperturas.marca(list(candidatas), ahora) if candidatas else set()
            for clave in sorted(nuevas, key=lambda c: (str(c[0]), c[1])):
                avisados |= await self._jugadores(candidatas[clave])
                resumen.aperturas += 1
            # Todos de una vez, al final: un solo encolado por transacción toma las filas
            # de la cola siempre en el mismo orden (varios, en órdenes distintos, podrían
            # bloquearse con otra transacción)
            await self._buzon.encola(numeros_de(avisados))
            resumen.jugadores = len(avisados)
        return resumen

    async def _jugadores(self, ronda: Round) -> set[UserId]:
        """Los de sus partidos (Ryder) y los de sus partidas de franja (stroke play)."""
        return jugadores_de(await grupos_de_la_ronda(self._uow, ronda.id))

    async def purga(self) -> int:
        """Las marcas de hace más de una semana, fuera."""
        async with self._uow:
            return await self._aperturas.purga(self._reloj() - CONSERVA_LAS_MARCAS)
