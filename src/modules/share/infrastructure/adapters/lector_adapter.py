"""Adaptador: cada cosa que se comparte, al lector que la sabe leer (ADR-068)."""

from uuid import UUID

from src.modules.share.application.ports.lectura_port import (
    ClasificacionLeida,
    ILectorDeClasificaciones,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
from src.modules.user.domain.value_objects.user_id import UserId


class LectorAdapter(ILectorDeClasificaciones):
    """
    Las estadísticas, las suyas; todo lo de una partida rápida, el de la partida rápida;
    una tarjeta de un torneo, el de las tarjetas; el resto, el de las clasificaciones.
    """

    def __init__(
        self,
        clasificaciones: ILectorDeClasificaciones,
        tarjetas: ILectorDeClasificaciones,
        rapida: ILectorDeClasificaciones,
        estadisticas: ILectorDeClasificaciones,
    ):
        self._clasificaciones = clasificaciones
        self._tarjetas = tarjetas
        self._rapida = rapida
        self._estadisticas = estadisticas

    async def lee(
        self,
        scope: ShareScope,
        target_id: UUID,
        quien: UserId,
        es_admin: bool,
        *,
        kind: ShareKind = ShareKind.STANDINGS,
        subject_id: UUID | None = None,
    ) -> ClasificacionLeida:
        if kind is ShareKind.STATS:
            lector = self._estadisticas
        elif scope is ShareScope.QUICK_MATCH:
            lector = self._rapida
        elif kind is ShareKind.SCORECARD:
            lector = self._tarjetas
        else:
            lector = self._clasificaciones
        return await lector.lee(scope, target_id, quien, es_admin, kind=kind, subject_id=subject_id)
