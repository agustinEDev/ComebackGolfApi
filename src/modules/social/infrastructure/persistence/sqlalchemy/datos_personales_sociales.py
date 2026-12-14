"""
Los datos personales de una cuenta en las tablas del módulo social, borrados al
anonimizarla (2 dic 2026, ADR-059). Cumple `IBorradorDeDatosPersonales` del módulo de
usuarios, sin importarlo: la composition root lo inyecta.

- Sus amistades y bloqueos, en los dos sentidos.
- Su actividad publicada y lo que la acompaña (logros ocultos y avisos de retirada).
- Las denuncias que hizo y las que recibió.
- Sus fotos de perfil.

Sus avisos «X pide entrar» (ADR-066) a otros, borrados: la solicitud ya no existe.

Y su nombre en los avisos de OTROS: al organizador le llega «Ana se ha apuntado a Copa X»
con `player_id` y `player_name` en el payload (revisión del 2 dic 2026). Esos avisos son
del organizador y se quedan, pero con «Jugador eliminado» en vez de su nombre. Es la única
clave de un payload con el nombre de otra persona: los demás llevan ids, que se resuelven
al leer (y una cuenta anonimizada ya se pinta así).
"""

from collections.abc import Mapping

from sqlalchemy import ColumnElement, Table, Text, cast, delete, func, or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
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
from src.modules.user.domain.entities.user import NOMBRE_VISIBLE_ANONIMO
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
        # Sus avisos «X pide entrar» a otros: su solicitud se retiró al borrarla (o ya se
        # decidió), así que no queda nada que aprobar; la tarjeta no lo ofrece ni cuenta
        # (11 dic 2026). Al cancelar una por la vía normal no se toca: no cuenta, y quien
        # la canceló sigue pudiendo pedirla otra vez
        solicitudes = await self._session.execute(
            delete(activity_events_table)
            .where(
                activity_events_table.c.type == ActivityEventType.INVITE_LINK_ENTRY_REQUESTED,
                activity_events_table.c.payload["player_id"].astext == str(user_id.value),
            )
            .execution_options(synchronize_session=False)
        )
        borradas["entry_requested_notices"] = filas_afectadas(solicitudes)
        renombrados = await self._session.execute(
            update(activity_events_table)
            .where(activity_events_table.c.payload["player_id"].astext == str(user_id.value))
            .values(
                payload=activity_events_table.c.payload.op("||")(
                    # Con su tipo: los argumentos de jsonb_build_object no se deducen solos
                    func.jsonb_build_object(
                        cast("player_name", Text), cast(NOMBRE_VISIBLE_ANONIMO, Text)
                    )
                )
            )
            .execution_options(synchronize_session=False)
        )
        borradas["activity_events_renamed"] = filas_afectadas(renombrados)
        return borradas
