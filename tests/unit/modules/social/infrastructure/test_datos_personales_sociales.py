"""
El borrado de los datos sociales de una cuenta anonimizada, sin base de datos (revisión del
2 dic 2026): además de lo suyo, su nombre en los avisos de OTROS (el organizador recibe
«Ana se ha apuntado a Copa X» con `player_id` y `player_name` en el payload) se cambia por
«Jugador eliminado». La sentencia se comprueba compilada para Postgres; la prueba de
integración la ejecuta de verdad.

| Caso | Situación                                     | Resultado                                  |
|------|-----------------------------------------------|--------------------------------------------|
| S1   | avisos de otros con su id en `player_id`      | `player_name` = «Jugador eliminado»        |
| S2   | lo que cuenta                                 | la clave `activity_events_renamed`         |
"""

from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from src.modules.social.infrastructure.persistence.sqlalchemy.datos_personales_sociales import (
    SQLAlchemyDatosPersonalesSociales,
)
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio


def _sql(sentencia) -> str:
    return str(
        sentencia.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )


async def test_borrar_lo_social_renombra_al_jugador_en_los_avisos_de_otros():
    """
    Given: Una cuenta que se anonimiza
    When: Se borran sus datos sociales
    Then: Además de borrar lo suyo, se actualizan los avisos cuyo `player_id` es ella,
          poniendo `player_name` a «Jugador eliminado» (sin tocar el resto del payload)
    """
    sesion = MagicMock()
    resultado = MagicMock(rowcount=3)
    sesion.execute = AsyncMock(return_value=resultado)
    user_id = UserId.generate()

    borradas = await SQLAlchemyDatosPersonalesSociales(sesion).borra_los_de(user_id)

    sentencias = [_sql(llamada.args[0]) for llamada in sesion.execute.await_args_list]
    [renombrado] = [s for s in sentencias if s.startswith("UPDATE activity_events")]
    assert f"(activity_events.payload ->> 'player_id') = '{user_id.value}'" in renombrado
    assert (
        "activity_events.payload || jsonb_build_object(CAST('player_name' AS TEXT), "
        "CAST('Jugador eliminado' AS TEXT))" in renombrado
    )
    assert borradas["activity_events_renamed"] == 3
