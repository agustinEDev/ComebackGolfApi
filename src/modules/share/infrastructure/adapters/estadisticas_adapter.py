"""
Adaptador: las estadísticas del perfil, vistas desde compartir (ADR-068).

Siempre las de quien comparte (con su cuenta, nunca la del destino que llegue), con el
caso de uso de las estadísticas: su hándicap y su tendencia, su mejor vuelta entera, sus
birdies o mejor en bruto (un birdie es un birdie) y sus vueltas.
"""

from uuid import UUID

from src.modules.share.application.ports.lectura_port import (
    ClasificacionLeida,
    ILectorDeClasificaciones,
)
from src.modules.share.domain.value_objects.instantanea import (
    EstadisticasDelPerfil,
    EstadoDelJuego,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
from src.modules.user.application.use_cases.get_player_stats_use_case import (
    GetPlayerStatsUseCase,
)
from src.modules.user.domain.value_objects.user_id import UserId


class LectorDeEstadisticasAdapter(ILectorDeClasificaciones):
    """Las estadísticas de quien comparte."""

    def __init__(self, estadisticas: GetPlayerStatsUseCase):
        self._estadisticas = estadisticas

    async def lee(
        self,
        scope: ShareScope,
        target_id: UUID,
        quien: UserId,
        es_admin: bool,
        *,
        kind: ShareKind = ShareKind.STATS,
        subject_id: UUID | None = None,
    ) -> ClasificacionLeida:
        resumen = await self._estadisticas.execute(quien)
        desglose = await self._estadisticas.execute_breakdown(quien)
        return ClasificacionLeida(
            # El título es quien comparte: lo pone el caso de uso con su nombre visible
            titulo="",
            subtitulo=None,
            dia=None,
            estado=EstadoDelJuego.FINAL,
            contenido=EstadisticasDelPerfil(
                handicap=resumen.handicap,
                tendencia=resumen.handicap_trend,
                mejor_vuelta=resumen.best_round,
                birdies=desglose.gross_distribution.birdie_or_better,
                vueltas=resumen.rounds_played,
            ),
            player_ids=(),
        )
