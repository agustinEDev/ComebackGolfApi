"""
Los datos personales de una cuenta en las tablas del módulo social, borrados al
anonimizarla (2 dic 2026, ADR-059). Cumple `IBorradorDeDatosPersonales` del módulo de
usuarios, sin importarlo: la composition root lo inyecta.

- Sus amistades y bloqueos, en los dos sentidos.
- Su actividad publicada y lo que la acompaña (logros ocultos y avisos de retirada).
- Las denuncias que hizo y las que recibió.
- Sus fotos de perfil.
"""

from collections.abc import Mapping

from sqlalchemy import ColumnElement, Table, delete, or_
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.social.infrastructure.persistence.mappers.activity_event_mapper import (
    activity_events_table,
    withdrawn_hidden_achievements_table,
    withdrawn_tee_time_notices_table,
)
from src.modules.social.infrastructure.persistence.mappers.friendship_mapper import (
    friendships_table,
)
from src.modules.social.infrastructure.persistence.mappers.player_report_mapper import (
    player_reports_table,
)
from src.modules.social.infrastructure.persistence.mappers.profile_photo_mapper import (
    profile_photos_table,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.infrastructure.persistence.filas_afectadas import filas_afectadas


def _suyas(user_id: UserId) -> list[tuple[Table, ColumnElement[bool]]]:
    """Cada tabla con la condición de sus filas."""
    amistades = friendships_table.c
    denuncias = player_reports_table.c
    return [
        (
            friendships_table,
            or_(amistades.requester_id == user_id, amistades.addressee_id == user_id),
        ),
        (activity_events_table, activity_events_table.c.user_id == user_id),
        (
            withdrawn_hidden_achievements_table,
            withdrawn_hidden_achievements_table.c.user_id == user_id,
        ),
        (withdrawn_tee_time_notices_table, withdrawn_tee_time_notices_table.c.user_id == user_id),
        (
            player_reports_table,
            or_(denuncias.reporter_id == user_id, denuncias.reported_id == user_id),
        ),
        (profile_photos_table, profile_photos_table.c.user_id == user_id),
    ]


class SQLAlchemyDatosPersonalesSociales:
    """Borra lo suyo de las tablas sociales, en la sesión (y la transacción) abierta."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def borra_los_de(self, user_id: UserId) -> Mapping[str, int]:
        """Borra sus filas; cuántas de cada tabla."""
        borradas: dict[str, int] = {}
        for tabla, condicion in _suyas(user_id):
            resultado = await self._session.execute(
                delete(tabla).where(condicion).execution_options(synchronize_session=False)
            )
            borradas[tabla.name] = filas_afectadas(resultado)
        return borradas
