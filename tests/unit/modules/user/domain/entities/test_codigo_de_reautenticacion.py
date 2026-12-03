"""
El código por correo, con su propósito (ADR-061, 3 dic 2026).

| Caso | Situación                                          | Resultado                      |
|------|----------------------------------------------------|--------------------------------|
| P1   | código de reautenticarse con su propósito          | casa                           |
| P2   | código de reautenticarse, comprobado para borrar   | no casa                        |
| P3   | código de borrar, comprobado para reautenticarse   | no casa                        |
| P4   | código de borrar sin propósito (los de la 2.85.0)  | casa como antes                |
| P5   | guardar el de reautenticarse                       | caduca en 10 minutos           |
| P6   | guardar sin decir cuánto                           | 15 minutos (el de borrar)      |
| R1   | email-disabled                                     | se apunta cuándo               |
| R2   | email-disabled otra vez                            | se queda el primero            |
| R3   | email-enabled posterior                            | se borra                       |
| R4   | email-enabled anterior a la desactivación          | no la deshace                  |
| R5   | email-enabled sin desactivación                    | nada cambia                    |
| R6   | email-enabled sin fecha                            | se borra                       |
"""

from datetime import timedelta

import pytest

from src.modules.user.domain.entities.user import REAUTHENTICATION_CODE_LIFETIME, User
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.codigo_de_borrado import (
    PropositoDelCodigo,
    codigo_casa,
    hash_del_codigo,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

AHORA = ahora_utc_sin_zona()
REAUTENTICAR = PropositoDelCodigo.REAUTENTICAR
BORRAR = PropositoDelCodigo.BORRAR_LA_CUENTA


@pytest.fixture(scope="module")
def de_reautenticar() -> str:
    return hash_del_codigo("042137", REAUTENTICAR)


@pytest.fixture(scope="module")
def de_borrar() -> str:
    return hash_del_codigo("042137")


def test_p1_reauthentication_code_matches_for_its_purpose(de_reautenticar):
    """Given un código de reautenticarse / When se comprueba para eso / Then casa."""
    assert codigo_casa("042137", de_reautenticar, REAUTENTICAR) is True
    assert codigo_casa("042138", de_reautenticar, REAUTENTICAR) is False


def test_p2_reauthentication_code_does_not_delete_the_account(de_reautenticar):
    """Given un código de reautenticarse / When se comprueba para borrar / Then no casa."""
    assert codigo_casa("042137", de_reautenticar, BORRAR) is False
    assert codigo_casa("042137", de_reautenticar) is False


def test_p3_deletion_code_does_not_reauthenticate(de_borrar):
    """Given un código de borrar / When se comprueba para reautenticarse / Then no casa."""
    assert codigo_casa("042137", de_borrar, REAUTENTICAR) is False


def test_p4_deletion_code_without_purpose_matches_like_in_2_85(de_borrar):
    """
    Given: Un código de borrar como los de la 2.85.0 (el bcrypt del código tal cual)
    When: Se comprueba para borrar
    Then: Casa: los ya enviados siguen valiendo
    """
    assert codigo_casa("042137", de_borrar, BORRAR) is True
    assert codigo_casa("042137", de_borrar) is True


def test_p5_saving_the_reauthentication_code_lasts_10_minutes():
    """Given una cuenta / When guarda el código de reautenticarse / Then caduca en 10 min."""
    user = User.create_from_oauth("Ana", "Apple", "ana.a@example.com")

    user.guarda_el_codigo_de_borrado("hash", AHORA, dura=REAUTHENTICATION_CODE_LIFETIME)

    assert user.deletion_code_expires_at == AHORA + timedelta(minutes=10)
    assert user.codigo_de_borrado_vigente(AHORA + timedelta(minutes=10)) == "hash"
    assert user.codigo_de_borrado_vigente(AHORA + timedelta(minutes=10, seconds=1)) is None


def test_p6_saving_without_a_lifetime_keeps_the_15_minutes():
    """Given una cuenta / When guarda un código sin decir cuánto dura / Then 15 minutos."""
    user = User.create_from_oauth("Ana", "Apple", "ana.a@example.com")

    user.guarda_el_codigo_de_borrado("hash", AHORA)

    assert user.deletion_code_expires_at == AHORA + timedelta(minutes=15)


def _vinculo() -> UserOAuthAccount:
    return UserOAuthAccount.create(UserId.generate(), OAuthProvider.APPLE, "sub", "x@icloud.com")


def test_r1_email_disabled_records_when():
    """Given un vínculo / When Apple dice email-disabled / Then se apunta cuándo."""
    vinculo = _vinculo()

    assert vinculo.desactiva_el_reenvio(AHORA) is True
    assert vinculo.email_relay_disabled_at == AHORA


def test_r2_email_disabled_twice_keeps_the_first():
    """Given ya desactivado / When llega otro email-disabled / Then nada cambia."""
    vinculo = _vinculo()
    vinculo.desactiva_el_reenvio(AHORA)

    assert vinculo.desactiva_el_reenvio(AHORA + timedelta(hours=1)) is False
    assert vinculo.email_relay_disabled_at == AHORA


def test_r3_a_later_email_enabled_clears_it():
    """Given desactivado / When llega un email-enabled posterior / Then se borra."""
    vinculo = _vinculo()
    vinculo.desactiva_el_reenvio(AHORA)

    assert vinculo.activa_el_reenvio(AHORA + timedelta(seconds=1)) is True
    assert vinculo.email_relay_disabled_at is None


def test_r3b_an_email_enabled_at_the_same_instant_clears_it():
    """Given desactivado / When llega un email-enabled del mismo instante / Then se borra."""
    vinculo = _vinculo()
    vinculo.desactiva_el_reenvio(AHORA)

    assert vinculo.activa_el_reenvio(AHORA) is True
    assert vinculo.email_relay_disabled_at is None


def test_r4_an_older_email_enabled_does_not_undo_it():
    """Given desactivado / When llega tarde un email-enabled anterior / Then sigue."""
    vinculo = _vinculo()
    vinculo.desactiva_el_reenvio(AHORA)

    assert vinculo.activa_el_reenvio(AHORA - timedelta(seconds=1)) is False
    assert vinculo.email_relay_disabled_at == AHORA


def test_r5_email_enabled_without_disabled_changes_nothing():
    """Given sin desactivar / When llega email-enabled / Then nada cambia."""
    vinculo = _vinculo()

    assert vinculo.activa_el_reenvio(AHORA) is False
    assert vinculo.email_relay_disabled_at is None


def test_r6_email_enabled_without_a_time_clears_it():
    """Given desactivado / When llega email-enabled sin fecha / Then se borra."""
    vinculo = _vinculo()
    vinculo.desactiva_el_reenvio(AHORA)

    assert vinculo.activa_el_reenvio(None) is True
    assert vinculo.email_relay_disabled_at is None
