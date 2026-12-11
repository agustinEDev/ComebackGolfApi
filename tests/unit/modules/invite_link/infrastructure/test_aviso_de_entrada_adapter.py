"""El adaptador del aviso de entrada pasa a social lo que le dicen (ADR-066)."""

from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.invite_link.infrastructure.adapters.aviso_de_entrada_adapter import (
    AvisoDeEntradaPorEnlaceAdapter,
)
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio


class _Publica:
    def __init__(self):
        self.pedidos: list = []

    async def execute(self, request):
        self.pedidos.append(request)


async def test_silent_notice_carries_when_the_player_was_admitted():
    """
    Given: quien entró al apagar la aprobación, admitido en un momento
    When: se avisa en silencio
    Then: social recibe el silencio y ese momento (para no pisar un aviso posterior)
    """
    publica = _Publica()
    link = SimpleNamespace(
        target_kind=InviteTargetKind.COMPETITION,
        target_id=uuid4(),
        created_by=UserId.generate(),
    )
    ficha = SimpleNamespace(name="Copa", course_name="La Reserva")
    admitido_en = datetime(2026, 12, 12, 10, 0)

    await AvisoDeEntradaPorEnlaceAdapter(publica).entro(
        link, ficha, UserId.generate(), silencioso=True, admitido_en=admitido_en
    )

    (pedido,) = publica.pedidos
    assert (pedido.silent, pedido.silent_admitted_at) == (True, admitido_en)
