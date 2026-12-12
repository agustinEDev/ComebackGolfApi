"""
La cola sin cobertura contra un hueco que alguien ocupa antes de vaciarse (2.ª pasada del
Kind, 12 dic 2026; ADR-066): por la API, con la hora de anotar de la cola.

| Caso | Ana manda al id viejo del hueco, ya ocupado por Juan           | Resultado                   |
|------|----------------------------------------------------------------|-----------------------------|
| K1   | el hoyo 2, anotado (en la cola) un minuto antes de ocupar      | 200, de Juan, en su tarjeta |
| K2   | el hoyo 3, sin hora (un envío normal tras ocupar)              | 404 como siempre            |
| K3   | el hoyo 3, con la hora de ahora (anotado tras ocupar)          | 404                         |
"""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient

from tests.conftest import set_auth_cookies
from tests.integration.api.v1.test_huecos_reservados_endpoints import (
    PARTIDAS,
    _empieza,
    _ocupa,
    _partida_con_hueco,
    _persona,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def _manda(client, ana, partida, hueco, hoyo, anotado=None):
    set_auth_cookies(client, ana["cookies"])
    cuerpo = {"score": 5}
    if anotado is not None:
        cuerpo["annotated_at"] = anotado.isoformat()
    return await client.post(
        f"{PARTIDAS}/{partida}/participants/{hueco}/holes/{hoyo}/score", json=cuerpo
    )


async def test_a_queued_score_from_before_the_claim_reaches_the_claimer(client: AsyncClient):
    """K1, K2, K3. Given Juan ocupó el hueco / When Ana vacía su cola / Then solo lo de antes."""
    ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
    partida, hueco, token = await _partida_con_hueco(client, ana)
    await _empieza(client, ana, partida)
    antes = datetime.now(UTC) - timedelta(minutes=1)
    assert (await _ocupa(client, juan, token, hueco)).status_code == 200

    de_antes = await _manda(client, ana, partida, hueco, 2, anotado=antes)
    sin_hora = await _manda(client, ana, partida, hueco, 3)
    de_ahora = await _manda(client, ana, partida, hueco, 3, anotado=datetime.now(UTC))

    assert de_antes.status_code == 200, de_antes.text
    assert de_antes.json()["participant_id"] == juan["user"]["id"]
    assert (sin_hora.status_code, de_ahora.status_code) == (404, 404)
    set_auth_cookies(client, juan["cookies"])
    detalle = (await client.get(f"{PARTIDAS}/{partida}")).json()
    suyos = [
        (h["hole_number"], h["score"])
        for h in detalle["hole_scores"]
        if h["participant_id"] == juan["user"]["id"]
    ]
    assert suyos == [(2, 5)]
