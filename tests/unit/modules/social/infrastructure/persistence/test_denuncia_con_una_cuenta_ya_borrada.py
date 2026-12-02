"""
Guardar una denuncia cuando una de las dos cuentas acaba de borrarse (1 dic 2026).

La clave ajena de player_reports choca al enviar el INSERT: el repositorio la traduce a
un error del dominio según cuál de las dos sea, y el resto sube tal cual.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

from src.modules.social.domain.entities.player_report import (
    PlayerReport,
    ReportedAccountGoneError,
    ReporterAccountGoneError,
)
from src.modules.social.infrastructure.persistence.mappers.player_report_mapper import (
    FK_DE_QUIEN_DENUNCIA,
    FK_DEL_DENUNCIADO,
)
from src.modules.social.infrastructure.persistence.sqlalchemy.player_report_repository import (
    SQLAlchemyPlayerReportRepository,
)
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio


class _AsyncpgError(Exception):
    def __init__(self, sqlstate: str, constraint_name: str | None):
        super().__init__(f"violates constraint {constraint_name}")
        self.sqlstate = sqlstate
        self.constraint_name = constraint_name


def _repo(sqlstate: str, restriccion: str | None):
    sesion = MagicMock()
    sesion.flush = AsyncMock(
        side_effect=IntegrityError(
            "INSERT INTO player_reports ...", {}, _AsyncpgError(sqlstate, restriccion)
        )
    )
    return SQLAlchemyPlayerReportRepository(sesion)


def _denuncia() -> PlayerReport:
    return PlayerReport.create(
        reporter_id=UserId.generate(), reported_id=UserId.generate(), reason="OTHER"
    )


@pytest.mark.parametrize(
    ("restriccion", "error"),
    [
        (FK_DEL_DENUNCIADO, ReportedAccountGoneError),
        (FK_DE_QUIEN_DENUNCIA, ReporterAccountGoneError),
    ],
)
async def test_guardar_ya_con_una_cuenta_borrada_dice_cual(restriccion, error):
    """
    Given: El INSERT choca con la clave ajena del denunciado (o de quien denuncia)
    When: Se guarda con add_now
    Then: Sale el error del dominio de esa cuenta
    """
    with pytest.raises(error):
        await _repo("23503", restriccion).add_now(_denuncia())


async def test_guardar_ya_con_otro_choque_no_se_traduce():
    """Given: otro choque (23505) / When: add_now / Then: sube el IntegrityError tal cual."""
    with pytest.raises(IntegrityError):
        await _repo("23505", "player_reports_pkey").add_now(_denuncia())
