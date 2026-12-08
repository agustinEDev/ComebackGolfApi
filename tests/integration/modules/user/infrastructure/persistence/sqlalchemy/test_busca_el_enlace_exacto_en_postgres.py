"""
El repositorio de Postgres encuentra la cuenta de un enlace de restablecer SOLO por el
SHA-256 exacto del token. Es la única comprobación del token en producción: el dominio
compara después el hash guardado de la propia cuenta, que siempre coincide. Misma tabla
que tests/unit/.../test_in_memory_busca_el_enlace_exacto.py.

Los tokens son fijos (`secrets.token_urlsafe` parcheado): los tests no calculan el hash
de un token generado.
"""

import secrets

import pytest

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.token_hash import hash_del_enlace
from src.modules.user.infrastructure.persistence.sqlalchemy.user_repository import (
    SQLAlchemyUserRepository,
)

pytestmark = pytest.mark.integration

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
async def test_only_the_exact_link_finds_its_account(db_session, monkeypatch, pedido, quien):
    repo = SQLAlchemyUserRepository(db_session)
    ana = _con_enlace(monkeypatch, "Ana", "ana.enlace@example.com", DE_ANA)
    luis = _con_enlace(monkeypatch, "Luis", "luis.enlace@example.com", DE_LUIS)
    await repo.save(ana)
    await repo.save(luis)
    await db_session.commit()

    encontrada = await repo.find_by_password_reset_token(pedido)

    esperada = {"ana": ana, "luis": luis}.get(quien)
    assert (encontrada.id if encontrada else None) == (esperada.id if esperada else None)
