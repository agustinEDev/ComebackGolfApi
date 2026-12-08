"""
El repositorio en memoria encuentra la cuenta de un enlace de restablecer SOLO por el
SHA-256 exacto del token (como el de Postgres, ver
tests/integration/.../test_busca_el_enlace_exacto_en_postgres.py).

Es la única comprobación del token en producción: el dominio compara después el hash
guardado de la propia cuenta, que siempre coincide.

  Token pedido                          | Resultado
  --------------------------------------|----------------------
  el de Ana                             | Ana
  el de Luis                            | Luis (no Ana)
  casi el de Ana (un carácter, prefijo, | None
    mayúscula)                          |
  vacío                                 | None
  el hash guardado de Ana como token    | None

Los tokens son fijos (`secrets.token_urlsafe` parcheado): los tests no calculan el hash
de un token generado.
"""

import secrets

import pytest

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.token_hash import hash_del_enlace
from src.modules.user.infrastructure.persistence.in_memory.in_memory_user_repository import (
    InMemoryUserRepository,
)

pytestmark = pytest.mark.asyncio

DE_ANA = "enlace-de-ana-0123456789"
DE_LUIS = "enlace-de-luis-0123456789"


def _con_enlace(monkeypatch, nombre: str, correo: str, fijo: str) -> User:
    cuenta = User.create(
        first_name=nombre, last_name="Ruiz", email_str=correo, plain_password="ValidPassword123!"
    )
    monkeypatch.setattr(secrets, "token_urlsafe", lambda _n: fijo)
    cuenta.generate_password_reset_token()
    return cuenta


@pytest.mark.parametrize(
    ("pedido", "quien"),
    [
        (DE_ANA, "ana"),
        (DE_LUIS, "luis"),
        ("enlace-de-ana-0123456788", None),
        ("enlace-de-ana-012345678", None),
        ("Enlace-de-ana-0123456789", None),
        ("", None),
        (hash_del_enlace(DE_ANA), None),
    ],
)
async def test_only_the_exact_link_finds_its_account(monkeypatch, pedido, quien):
    repo = InMemoryUserRepository()
    ana = _con_enlace(monkeypatch, "Ana", "ana@example.com", DE_ANA)
    luis = _con_enlace(monkeypatch, "Luis", "luis@example.com", DE_LUIS)
    await repo.save(ana)
    await repo.save(luis)

    encontrada = await repo.find_by_password_reset_token(pedido)

    esperada = {"ana": ana, "luis": luis}.get(quien)
    assert (encontrada.id if encontrada else None) == (esperada.id if esperada else None)
