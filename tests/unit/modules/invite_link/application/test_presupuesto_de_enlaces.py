"""
Crear y sacar otro comparten un presupuesto por usuario de enlaces nuevos: 100 en 24 h
entre los dos (ADR-066, CodeRabbit en #157). Cada uno es una fila que se queda.

| Caso | Situación                                          | Resultado                     |
|------|----------------------------------------------------|-------------------------------|
| P1   | 100 nuevos en las últimas 24 h; crea otro          | InviteLinkLimitReachedError   |
| P2   | Igual; saca otro                                   | InviteLinkLimitReachedError,  |
|      |                                                    | y el de antes sigue vivo      |
| P3   | Igual; pide el que ya tiene vivo                   | El mismo (no gasta)           |
| P4   | Igual; anula                                       | Anulado (no gasta)            |
| P5   | 99 en las últimas 24 h                             | Crea el número 100            |
| P6   | 100, pero de hace más de 24 h                      | Crea                          |
| P7   | 100 de otro usuario                                | Crea: el presupuesto es suyo  |
"""

from datetime import timedelta
from uuid import uuid4

import pytest

from src.modules.invite_link.application.exceptions import InviteLinkLimitReachedError
from src.modules.invite_link.application.presupuesto_de_enlaces import ENLACES_NUEVOS_AL_DIA
from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.unit.modules.invite_link.application.test_invite_link_use_cases import (
    COMP,
    _Escena,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
def escena():
    return _Escena()


async def _gastados(escena, cuantos, hace=timedelta(hours=1), de=None):
    """`cuantos` enlaces ya anulados de `de` (el creador), creados hace `hace`."""
    cuando = ahora_utc_sin_zona() - hace
    for _ in range(cuantos):
        link = InviteLink.create(COMP, uuid4(), de or escena.creador, cuando)
        link.revoke(cuando)
        await escena.uow.invite_links.add_unless_one_is_live(link)


async def test_create_with_budget_spent_raises_limit_reached(escena):
    """Given: 100 enlaces nuevos suyos en 24 h When: crea otro Then: límite (P1)"""
    await _gastados(escena, ENLACES_NUEVOS_AL_DIA)

    with pytest.raises(InviteLinkLimitReachedError):
        await escena.mio(escena.destinos.alta())


async def test_rotate_with_budget_spent_raises_and_keeps_old_live(escena):
    """
    Given: su enlace vivo, y el presupuesto gastado
    When: saca otro
    Then: límite, y el de antes sigue vivo (no se anula sin dar otro) (P2)
    """
    torneo = escena.destinos.alta()
    enlace = await escena.mio(torneo)
    await _gastados(escena, ENLACES_NUEVOS_AL_DIA - 1)

    with pytest.raises(InviteLinkLimitReachedError):
        await escena.otro(enlace.id)

    assert (await escena.ver(enlace.token)).state == "OPEN"


async def test_get_live_link_with_budget_spent_returns_same(escena):
    """Given: su enlace vivo y el presupuesto gastado When: lo pide Then: el mismo (P3)"""
    torneo = escena.destinos.alta()
    enlace = await escena.mio(torneo)
    await _gastados(escena, ENLACES_NUEVOS_AL_DIA)

    assert (await escena.mio(torneo)).id == enlace.id


async def test_revoke_with_budget_spent_still_revokes(escena):
    """Given: su enlace vivo y el presupuesto gastado When: lo anula Then: anulado (P4)"""
    enlace = await escena.mio(escena.destinos.alta())
    await _gastados(escena, ENLACES_NUEVOS_AL_DIA)

    await escena.anular(enlace.id)

    assert (await escena.ver(enlace.token)).state == "REVOKED"


async def test_create_with_one_left_creates_it(escena):
    """Given: 99 en 24 h When: crea Then: el número 100 se crea (P5)"""
    await _gastados(escena, ENLACES_NUEVOS_AL_DIA - 1)

    enlace = await escena.mio(escena.destinos.alta())

    assert enlace.id is not None


async def test_create_with_budget_spent_over_a_day_ago_creates(escena):
    """Given: 100, de hace más de 24 h When: crea Then: se crea (P6)"""
    await _gastados(escena, ENLACES_NUEVOS_AL_DIA, hace=timedelta(hours=24, minutes=1))

    assert (await escena.mio(escena.destinos.alta())).id is not None


async def test_create_with_other_user_budget_spent_creates(escena):
    """Given: 100 de otro usuario When: el creador crea Then: se crea (P7)"""
    await _gastados(escena, ENLACES_NUEVOS_AL_DIA, de=UserId.generate())

    assert (await escena.mio(escena.destinos.alta())).id is not None
