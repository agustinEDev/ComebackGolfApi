"""
El código por correo, con su propósito (ADR-061, 3 dic 2026).

| Caso | Situación                                          | Resultado                      |
|------|----------------------------------------------------|--------------------------------|
| P1   | código de reautenticarse con su propósito          | casa                           |
| P2   | código de reautenticarse, comprobado para borrar   | no casa                        |
| P3   | código de borrar, comprobado para reautenticarse   | no casa                        |
| P4   | código de borrar sin propósito (los de la 2.85.0)  | casa como antes                |
| S1   | guardar el de reautenticarse                       | su casilla, 10 min, 0 fallos;  |
|      |                                                    | el de borrar, intacto          |
| S2   | en plazo / caducado                                | vigente / None                 |
| S3   | gastarlo (el suyo / otro hash)                     | se gasta una vez / nada        |
| S4   | cinco fallos                                       | anulado; el de borrar, intacto |
| S5   | un fallo con otro hash                             | no cuenta                      |
| S6   | anonimizar                                         | sin código ni borrado pendiente|
| D1   | Apple pide borrarla, dos veces                     | pendiente desde la primera     |
| D2   | olvidarlo                                          | ya no pendiente                |
| R1   | email-disabled                                     | desactivado desde cuándo       |
| R2   | email-disabled posterior otra vez                  | se queda el primero            |
| R3   | email-enabled posterior                            | activo                         |
| R3b  | email-enabled de la misma hora que el último       | nada cambia (estrictamente     |
|      |                                                    | posterior)                     |
| R4   | email-enabled anterior al último aviso             | nada cambia                    |
| R5   | email-disabled anterior a un enabled ya apuntado   | nada cambia (sigue activo)     |
| R6   | el mismo aviso otra vez                            | nada cambia                    |
"""

from datetime import timedelta

import pytest

from src.modules.user.domain.entities.user import (
    MAX_REAUTHENTICATION_CODE_ATTEMPTS,
    REAUTHENTICATION_CODE_LIFETIME,
    User,
)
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


def _sin_contrasena() -> User:
    return User.create_from_oauth("Ana", "Apple", "ana.a@example.com")


def test_s1_the_reauthentication_code_has_its_own_slot_for_10_minutes():
    """
    Given: Una cuenta con un código de borrar pedido
    When: Guarda uno de reautenticarse
    Then: Va a su casilla, caduca en 10 minutos con 0 fallos; el de borrar sigue igual
    """
    user = _sin_contrasena()
    user.guarda_el_codigo_de_borrado("de-borrar", AHORA)

    user.guarda_el_codigo_de_reautenticacion("de-reautenticar", AHORA)

    assert user.reauth_code_hash == "de-reautenticar"
    assert user.reauth_code_expires_at == AHORA + timedelta(minutes=10)
    assert timedelta(minutes=10) == REAUTHENTICATION_CODE_LIFETIME
    assert user.reauth_code_attempts == 0
    assert user.deletion_code_hash == "de-borrar"


def test_s2_the_code_is_valid_until_10_minutes():
    """Given un código / When se mira a los 10 min y a los 10 min y 1 s / Then vale / no."""
    user = _sin_contrasena()
    user.guarda_el_codigo_de_reautenticacion("h", AHORA)

    assert user.codigo_de_reautenticacion_vigente(AHORA + timedelta(minutes=10)) == "h"
    assert user.codigo_de_reautenticacion_vigente(AHORA + timedelta(minutes=10, seconds=1)) is None
    assert _sin_contrasena().codigo_de_reautenticacion_vigente(AHORA) is None


def test_s3_spending_works_once_and_only_with_its_hash():
    """Given un código / When se gasta con otro hash, con el suyo y otra vez / Then F, T, F."""
    user = _sin_contrasena()
    user.guarda_el_codigo_de_reautenticacion("h", AHORA)

    assert user.gasta_el_codigo_de_reautenticacion("otro", AHORA) is False
    assert user.gasta_el_codigo_de_reautenticacion("h", AHORA) is True
    assert user.gasta_el_codigo_de_reautenticacion("h", AHORA) is False
    assert user.reauth_code_hash is None


def test_s3b_an_expired_code_is_not_spent():
    """Given un código caducado / When se gasta / Then no."""
    user = _sin_contrasena()
    user.guarda_el_codigo_de_reautenticacion("h", AHORA)

    assert user.gasta_el_codigo_de_reautenticacion("h", AHORA + timedelta(minutes=11)) is False


def test_s4_the_fifth_failure_voids_it_and_leaves_the_deletion_code():
    """Given los dos códigos / When cinco fallos del de reautenticarse / Then anulado; el otro no."""
    user = _sin_contrasena()
    user.guarda_el_codigo_de_borrado("de-borrar", AHORA)
    user.guarda_el_codigo_de_reautenticacion("h", AHORA)

    resultados = [
        user.apunta_un_fallo_del_codigo_de_reautenticacion("h")
        for _ in range(MAX_REAUTHENTICATION_CODE_ATTEMPTS)
    ]

    assert MAX_REAUTHENTICATION_CODE_ATTEMPTS == 5
    assert resultados == [False] * (MAX_REAUTHENTICATION_CODE_ATTEMPTS - 1) + [True]
    assert user.reauth_code_hash is None and user.reauth_code_attempts == 0
    assert user.deletion_code_hash == "de-borrar" and user.deletion_code_attempts == 0


def test_s4b_failures_count_one_by_one():
    """Given un código / When un fallo / Then 1 fallo y sigue."""
    user = _sin_contrasena()
    user.guarda_el_codigo_de_reautenticacion("h", AHORA)

    assert user.apunta_un_fallo_del_codigo_de_reautenticacion("h") is False
    assert user.reauth_code_attempts == 1 and user.reauth_code_hash == "h"


def test_s5_a_failure_with_another_hash_does_not_count():
    """Given un código / When un fallo con un hash que ya no es el suyo / Then no cuenta."""
    user = _sin_contrasena()
    user.guarda_el_codigo_de_reautenticacion("h", AHORA)

    assert user.apunta_un_fallo_del_codigo_de_reautenticacion("viejo") is False
    assert user.reauth_code_attempts == 0
    assert _sin_contrasena().apunta_un_fallo_del_codigo_de_reautenticacion("h") is False


def test_s6_anonymizing_clears_the_code_and_the_pending_deletion():
    """Given código y borrado pendiente / When se anonimiza / Then nada de eso queda."""
    user = _sin_contrasena()
    user.guarda_el_codigo_de_reautenticacion("h", AHORA)
    user.apunta_el_borrado_de_apple(AHORA)

    user.anonimiza(AHORA)

    assert user.reauth_code_hash is None and user.reauth_code_expires_at is None
    assert user.reauth_code_attempts == 0
    assert user.apple_deletion_requested_at is None


def test_d1_apple_deletion_pending_keeps_the_first_time():
    """Given sin pendiente / When Apple lo pide dos veces / Then pendiente desde la primera."""
    user = _sin_contrasena()

    user.apunta_el_borrado_de_apple(AHORA)
    user.apunta_el_borrado_de_apple(AHORA + timedelta(days=1))

    assert user.apple_deletion_requested_at == AHORA


def test_d2_forgetting_the_pending_deletion():
    """Given pendiente / When se olvida / Then ya no."""
    user = _sin_contrasena()
    user.apunta_el_borrado_de_apple(AHORA)

    user.olvida_el_borrado_de_apple()

    assert user.apple_deletion_requested_at is None


def _vinculo() -> UserOAuthAccount:
    return UserOAuthAccount.create(UserId.generate(), OAuthProvider.APPLE, "sub", "x@icloud.com")


def _apunta(vinculo, desactivado, cuando):
    return vinculo.apunta_el_reenvio(desactivado=desactivado, cuando=cuando)


def test_r1_email_disabled_records_when():
    """Given un vínculo / When email-disabled / Then desactivado desde cuándo."""
    vinculo = _vinculo()

    assert _apunta(vinculo, True, AHORA) is True
    assert vinculo.email_relay_disabled_at == AHORA
    assert vinculo.email_relay_event_at == AHORA


def test_r2_a_later_email_disabled_keeps_the_first():
    """Given desactivado / When llega otro email-disabled posterior / Then desde el primero."""
    vinculo = _vinculo()
    _apunta(vinculo, True, AHORA)

    _apunta(vinculo, True, AHORA + timedelta(hours=1))

    assert vinculo.email_relay_disabled_at == AHORA
    assert vinculo.email_relay_event_at == AHORA + timedelta(hours=1)


def test_r3_a_later_email_enabled_clears_it():
    """Given desactivado / When email-enabled un segundo después / Then activo."""
    vinculo = _vinculo()
    _apunta(vinculo, True, AHORA)

    assert _apunta(vinculo, False, AHORA + timedelta(seconds=1)) is True
    assert vinculo.email_relay_disabled_at is None


def test_r3b_an_email_enabled_of_the_same_second_changes_nothing():
    """
    Given: Desactivado a una hora
    When: Llega un email-enabled con la MISMA hora
    Then: Nada cambia: solo cuenta uno estrictamente posterior (no se sabe cuál fue antes)
    """
    vinculo = _vinculo()
    _apunta(vinculo, True, AHORA)

    assert _apunta(vinculo, False, AHORA) is False
    assert vinculo.email_relay_disabled_at == AHORA


def test_r4_an_older_email_enabled_changes_nothing():
    """Given desactivado / When llega tarde un email-enabled anterior / Then sigue."""
    vinculo = _vinculo()
    _apunta(vinculo, True, AHORA)

    assert _apunta(vinculo, False, AHORA - timedelta(seconds=1)) is False
    assert vinculo.email_relay_disabled_at == AHORA
    assert vinculo.email_relay_event_at == AHORA


def test_r5_an_older_email_disabled_after_an_enable_changes_nothing():
    """
    Given: Un email-enabled ya apuntado
    When: Llega tarde un email-disabled anterior
    Then: Nada cambia: sigue activo (el orden de llegada no manda, la hora del evento sí)
    """
    vinculo = _vinculo()
    _apunta(vinculo, False, AHORA)

    assert _apunta(vinculo, True, AHORA - timedelta(seconds=1)) is False
    assert vinculo.email_relay_disabled_at is None


def test_r6_the_same_notification_again_changes_nothing():
    """Given un email-disabled apuntado / When llega el mismo otra vez / Then False."""
    vinculo = _vinculo()
    _apunta(vinculo, True, AHORA)

    assert _apunta(vinculo, True, AHORA) is False
