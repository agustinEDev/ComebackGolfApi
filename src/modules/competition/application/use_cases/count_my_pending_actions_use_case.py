"""
Caso de uso: cuánto espera a un jugador en las competiciones (ADR-063).

Alimenta el número del icono de la app, junto con Actividad y las partidas rápidas. Cuenta
lo mismo que «Requiere tu atención» de la web, y en un número FIJO de consultas:

- Invitaciones (sus ids), competiciones con solicitudes por aprobar y sesiones sin
  partidos: una consulta cada una.
- Partidos y partidas de hoy: se leen los abiertos del jugador, sus rondas, las zonas de
  sus campos y los hoyos por validar, una lectura de cada; la regla de qué abre hoy es la
  del dominio (`partidos_que_esperan`).
- Sobres, hándicaps sin actualizar con la RFEG y plazas de la lista de espera: una sola
  consulta dice si puede haber alguno. Casi nunca; cuando sí, cuenta el caso de uso que ya
  alimenta la web, así que el número y la tarjeta salen de la misma regla.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from src.modules.competition.application.dto.pending_actions_dto import (
    CountMyPendingActionsRequestDTO,
    MyPendingActionsCountDTO,
)
from src.modules.competition.application.ports.competition_timezone import ICompetitionTimezone
from src.modules.competition.application.ports.lo_que_espera_al_jugador_port import (
    ILoQueEsperaAlJugador,
)
from src.modules.competition.application.services.partidos_que_esperan import (
    partidos_que_esperan,
)
from src.modules.competition.application.use_cases.list_my_handicaps_not_updated_use_case import (
    ListMyHandicapsNotUpdatedUseCase,
)
from src.modules.competition.application.use_cases.list_my_pending_envelopes_use_case import (
    ListMyPendingEnvelopesUseCase,
)
from src.modules.competition.application.use_cases.listas_de_espera_use_case import (
    MisPlazasAsignadasUseCase,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_en_utc

# Hoy en el campo puede ser ayer o mañana en UTC (de -12 h a +14 h): un día a cada lado
_MARGEN_DE_ZONAS = timedelta(days=1)


class CountMyPendingActionsUseCase:
    """Lo que espera al jugador en las competiciones, contado por tipo."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        lo_que_espera: ILoQueEsperaAlJugador,
        zonas: ICompetitionTimezone,
        sobres: ListMyPendingEnvelopesUseCase,
        handicaps: ListMyHandicapsNotUpdatedUseCase,
        plazas: MisPlazasAsignadasUseCase,
        reloj: Callable[[], datetime] = ahora_en_utc,
    ):
        """
        Args:
            uow: Unit of Work del módulo (las rondas de los partidos)
            lo_que_espera: Los recuentos y lecturas fijas
            zonas: La zona de cada campo, que decide qué abre hoy
            sobres, handicaps, plazas: Los casos de uso de la web, para lo poco frecuente
            reloj: La hora del SERVIDOR, con zona
        """
        self._uow = uow
        self._lo_que_espera = lo_que_espera
        self._zonas = zonas
        self._sobres = sobres
        self._handicaps = handicaps
        self._plazas = plazas
        self._reloj = reloj

    async def execute(self, request: CountMyPendingActionsRequestDTO) -> MyPendingActionsCountDTO:
        """Cuenta cada cosa una vez."""
        user_id = UserId(request.user_id)
        ahora = self._reloj()
        ahora = ahora if ahora.tzinfo else ahora.replace(tzinfo=UTC)
        hoy = ahora.astimezone(UTC).date()
        consulta = self._lo_que_espera

        invitaciones = await consulta.invitaciones_por_contestar(
            user_id, request.verified_email, ahora.astimezone(UTC).replace(tzinfo=None)
        )
        solicitudes = await consulta.solicitudes_por_aprobar(user_id)
        sesiones = await consulta.sesiones_sin_partidos(user_id)
        pistas = await consulta.pistas(user_id)
        partidos = await self._partidos(user_id, ahora, hoy)

        # Los casos de uso de la web abren su propia unidad de trabajo: después, en serie
        sobres = len(await self._sobres.execute(user_id)) if pistas.sobres else 0
        como_organizador: list[str] = []
        como_jugador: list[str] = []
        if pistas.handicaps:
            sin_actualizar = await self._handicaps.execute(user_id)
            como_organizador = [str(h.competition_id) for h in sin_actualizar.as_organizer]
            como_jugador = [str(h.competition_id) for h in sin_actualizar.as_player]
        plazas = (
            [str(p.round_id) for p in await self._plazas.execute(user_id)] if pistas.plazas else []
        )

        return MyPendingActionsCountDTO(
            invitations=len(invitaciones),
            # Una por competición, como la tarjeta de la web; y cada solicitud, para que su
            # aviso de «pide entrar» no cuente otra vez (ADR-066)
            enrollment_requests=len({competicion for competicion, _ in solicitudes}),
            enrollment_request_entries=[[c, u] for c, u in solicitudes],
            sessions_without_matches=sesiones,
            matches=partidos,
            envelopes=sobres,
            assigned_places=len(plazas),
            handicaps_not_updated=len(como_organizador) + len(como_jugador),
            invitation_ids=invitaciones,
            assigned_place_round_ids=plazas,
            handicaps_competition_ids_as_organizer=como_organizador,
            handicaps_competition_ids_as_player=como_jugador,
        )

    async def _partidos(self, user_id: UserId, ahora: datetime, hoy: date) -> int:
        """Los partidos y partidas que le esperan: lecturas fijas y la regla del dominio."""
        desde, hasta = hoy - _MARGEN_DE_ZONAS, hoy + _MARGEN_DE_ZONAS
        partidos = await self._lo_que_espera.partidos_abiertos(user_id, desde, hasta)
        partidas = await self._lo_que_espera.partidas_abiertas(user_id, desde, hasta)
        if not partidos and not partidas:
            return 0
        por_validar = (
            await self._lo_que_espera.hoyos_por_validar([p.id for p in partidos])
            if partidos
            else set()
        )
        ids = list({p.round_id for p in partidos} | {p.round_id for p in partidas})
        async with self._uow:
            rondas = {r.id: r for r in await self._uow.rounds.find_by_ids(ids)}
        zonas = await self._zonas.for_courses(list({r.golf_course_id for r in rondas.values()}))
        return partidos_que_esperan(user_id, partidos, por_validar, partidas, rondas, zonas, ahora)
