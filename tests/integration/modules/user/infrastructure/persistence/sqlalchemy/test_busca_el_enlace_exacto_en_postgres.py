"""
El repositorio de Postgres encuentra la cuenta de un enlace de restablecer SOLO por el
SHA-256 exacto del token. Es la única comprobación del token en producción: el dominio
compara después el hash guardado de la propia cuenta, que siempre coincide. Misma tabla
que tests/unit/.../test_in_memory_busca_el_enlace_exacto.py.

Los tokens son fijos (`secrets.token_urlsafe` parcheado): los tests no calculan el hash
de un token generado.
"""

import secrets
from datetime import timedelta
from unittest.mock import patch

import pytest

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.token_hash import hash_del_enlace
from src.modules.user.infrastructure.persistence.sqlalchemy.user_repository import (
    SQLAlchemyUserRepository,
)

pytestmark = pytest.mark.integration

DE_ANA = "enlace-de-ana-0123456789"
DE_LUIS = "enlace-de-luis-0123456789"


EN_CLARO = "reset-en-claro-de-antes-0123456789abcdef012"


def _con_enlace(nombre: str, correo: str, fijo: str) -> User:
    cuenta = User.create(
        first_name=nombre, last_name="Ruiz", email_str=correo, plain_password="ValidPassword123!"
    )
    with patch.object(secrets, "token_urlsafe", return_value=fijo):
        cuenta.generate_password_reset_token()
    return cuenta


def _con_enlace_en_claro(correo: str) -> User:
    """Una fila de antes de la fase 3: el token guardado en claro, aún en plazo."""
    cuenta = User.create(
        first_name="Eva", last_name="Ruiz", email_str=correo, plain_password="ValidPassword123!"
    )
    cuenta.generate_password_reset_token()
    cuenta._password_reset_token = EN_CLARO
    cuenta._reset_token_expires_at = cuenta.reset_token_expires_at + timedelta(hours=10)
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
async def test_only_the_exact_link_finds_its_account(db_session, pedido, quien):
    repo = SQLAlchemyUserRepository(db_session)
    ana = _con_enlace("Ana", "ana.enlace@example.com", DE_ANA)
    luis = _con_enlace("Luis", "luis.enlace@example.com", DE_LUIS)
    await repo.save(ana)
    await repo.save(luis)
    await db_session.commit()

    encontrada = await repo.find_by_password_reset_token(pedido)

    esperada = {"ana": ana, "luis": luis}.get(quien)
    assert (encontrada.id if encontrada else None) == (esperada.id if esperada else None)


async def test_a_plaintext_token_from_before_is_not_found_by_itself(db_session):
    """Una fila con el token en claro (formato de antes): ese token no la encuentra."""
    repo = SQLAlchemyUserRepository(db_session)
    await repo.save(_con_enlace_en_claro("eva.enlace@example.com"))
    await db_session.commit()

    assert await repo.find_by_password_reset_token(EN_CLARO) is None
