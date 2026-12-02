"""
Anonimizar una cuenta al borrarla (User.anonimiza, 2 dic 2026, ADR-059).

| Caso | Situación                                    | Resultado                                   |
|------|----------------------------------------------|---------------------------------------------|
| N1   | una cuenta con todos sus datos               | «Jugador eliminado», sin datos, inactiva    |
| N2   | el correo que ocupa su sitio                 | propio de la cuenta, válido, nunca entrega  |
| N3   | lo que se queda                              | id, alta y Términos aceptados               |
| N4   | anonimizar dos veces                         | AccountAnonymizedError                      |
| N5   | reactivar una anonimizada                    | AccountAnonymizedError; sigue inactiva      |
| N6   | una desactivada sin anonimizar               | se reactiva como siempre                    |
"""

from datetime import timedelta

import pytest

from src.modules.user.domain.entities.user import User, correo_anonimo
from src.modules.user.domain.exceptions import AccountAnonymizedError
from src.modules.user.domain.value_objects.avatar_source import AvatarSource
from src.modules.user.domain.value_objects.user_avatar_upload_id import UserAvatarUploadId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

AHORA = ahora_utc_sin_zona() - timedelta(minutes=1)


def _completa() -> User:
    """Una cuenta con todo lo personal relleno, para ver que no queda nada."""
    user = User.create(
        first_name="Carlos",
        last_name="Ruiz",
        email_str="carlos@test.com",
        plain_password="SecureP@ssw0rd123",
        country_code_str="ES",
    )
    user.update_profile(alias="Charly", gender="MALE")
    user.update_handicap(12.4)
    user.set_uploaded_avatar(UserAvatarUploadId.generate())
    user.request_email_change("nuevo@test.com", AHORA)
    user.generate_password_reset_token()
    user.guarda_el_codigo_de_borrado("bcrypt-del-codigo", AHORA)
    user.apunta_un_fallo_del_codigo("bcrypt-del-codigo")
    user.cuenta_un_correo_de_reset(AHORA)
    # Hasta bloquear el respaldo de la cuenta (50 fallos en la hora)
    for _ in range(50):
        user.record_failed_login(AHORA)
    user.apunta_el_aviso_de_fallos(AHORA)
    user.reserva_el_aviso_de_registro(AHORA)
    user.confirm_email_ownership()
    user.generate_verification_token(AHORA)
    user.mark_feed_as_seen(AHORA)
    user.accept_terms("2026-11")
    user.set_is_admin(True)
    return user


def test_anonimizar_una_cuenta_completa_la_deja_sin_datos_personales():
    """
    Given: Una cuenta con nombre, alias, correo, contraseña, hándicap, país, género,
           avatar, correo pendiente, enlaces, código de borrado y fallos de login
    When: Se anonimiza
    Then: Se pinta «Jugador eliminado» y no queda nada de eso; inactiva, sin verificar y
          con la fecha de la anonimización
    """
    user = _completa()

    user.anonimiza(AHORA)

    assert (user.first_name, user.last_name) == ("Jugador", "eliminado")
    assert user.display_name == "Jugador eliminado"
    assert user.get_full_name() == "Jugador eliminado"
    assert user.alias is None
    assert user.email == correo_anonimo(user.id)
    assert user.password is None and not user.has_password
    assert user.handicap is None and user.handicap_updated_at is None
    assert user.country_code is None and user.gender is None
    assert user.avatar_source == AvatarSource.NONE
    assert user.avatar_preset_id is None and user.active_avatar_upload_id is None
    # La columna, no solo lo que se enseña (que ya se esconde sin enlace)
    assert user._pending_email is None and user.pending_email_token is None
    assert user.pending_email_expires_at is None
    assert user.password_reset_token is None and user.reset_token_expires_at is None
    assert user.verification_token is None and user.verification_token_expires_at is None
    assert user.deletion_code_hash is None and user.deletion_code_expires_at is None
    assert user.deletion_code_attempts == 0
    assert user.failed_login_attempts == 0 and user.locked_until is None
    assert user.failed_login_notice_at is None and user.register_attempt_notice_at is None
    assert user.feed_last_seen_at is None
    assert user.password_reset_emails_in_window == 0
    assert user.password_reset_window_started_at is None
    assert user.failed_login_window_started_at is None
    assert user._failed_login_day_window_started_at is None
    assert user.failed_login_attempts_for_audit == 0
    assert user.share_activity is False
    assert user.email_verified is False
    assert user.is_admin is False
    assert user.is_active is False
    assert user.is_anonymized and user.anonymized_at == AHORA
    assert user.updated_at == AHORA


def test_anonimizar_con_un_avatar_de_la_galeria_lo_quita():
    """
    Given: Una cuenta con un avatar de la galería (preset)
    When: Se anonimiza
    Then: Sin avatar ni preset
    """
    user = _completa()
    user.set_preset_avatar(3)

    user.anonimiza(AHORA)

    assert user.avatar_source == AvatarSource.NONE and user.avatar_preset_id is None


def test_el_correo_anonimo_es_propio_valido_y_no_entrega():
    """
    Given: Dos cuentas anonimizadas
    When: Se mira el correo que ocupa el sitio del suyo
    Then: Uno distinto por cuenta (el correo es único en la tabla), con el id, en el dominio
          reservado `.example`, que nunca entrega
    """
    una, otra = _completa(), _completa()

    una.anonimiza(AHORA)
    otra.anonimiza(AHORA)

    assert una.email != otra.email
    assert str(una.email) == f"deleted-{una.id.value}@deleted.example"


def test_anonimizar_guarda_el_id_el_alta_y_los_terminos():
    """
    Given: Una cuenta que aceptó los Términos
    When: Se anonimiza
    Then: Se quedan su id, su fecha de alta y la versión aceptada (la prueba vive aparte)
    """
    user = _completa()
    id_, alta = user.id, user.created_at
    terminos = (user.terms_version, user.terms_accepted_at)

    user.anonimiza(AHORA)

    assert (user.id, user.created_at) == (id_, alta)
    assert (user.terms_version, user.terms_accepted_at) == terminos


def test_anonimizar_dos_veces_se_rechaza():
    """
    Given: Una cuenta ya anonimizada
    When: Se anonimiza otra vez
    Then: AccountAnonymizedError, y conserva la primera fecha
    """
    user = _completa()
    user.anonimiza(AHORA)

    with pytest.raises(AccountAnonymizedError):
        user.anonimiza(AHORA + timedelta(minutes=1))

    assert user.anonymized_at == AHORA


def test_reactivar_una_cuenta_anonimizada_se_rechaza():
    """
    Given: Una cuenta anonimizada
    When: Se reactiva
    Then: AccountAnonymizedError, y sigue inactiva
    """
    user = _completa()
    user.anonimiza(AHORA)

    with pytest.raises(AccountAnonymizedError):
        user.reactivate()

    assert user.is_active is False


def test_reactivar_una_desactivada_sin_anonimizar_la_reactiva():
    """
    Given: Una cuenta desactivada por el administrador
    When: Se reactiva
    Then: Vuelve a estar activa: solo la anonimizada no tiene vuelta atrás
    """
    user = _completa()
    user.deactivate()

    user.reactivate()

    assert user.is_active is True and not user.is_anonymized
