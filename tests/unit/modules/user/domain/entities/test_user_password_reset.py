"""
Tests unitarios para los métodos de password reset de la entidad User.

Este archivo contiene tests que verifican:
- generate_password_reset_token(): Generación de token seguro con expiración 24h
- can_reset_password(): Validación de token y expiración
- reset_password(): Cambio de contraseña e invalidación de token

Estructura:
- TestGeneratePasswordResetToken: Tests para generación de tokens
- TestCanResetPassword: Tests para validación de tokens
- TestResetPassword: Tests para el proceso completo de reseteo
"""

import secrets
from datetime import timedelta
from unittest.mock import patch

import pytest

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.exceptions.invalid_reset_token_error import InvalidResetTokenError
from src.modules.user.domain.value_objects.token_hash import hash_del_enlace
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


def _rebuild_user(user: User, **overrides) -> User:
    """
    Reconstruye un User con los mismos valores, sobrescribiendo los indicados.

    Tras la encapsulación de User (issue #109), sus atributos son de solo
    lectura vía @property. Los tests que necesitan simular un estado concreto
    (p.ej. un token ya expirado) reconstruyen la entidad en vez de mutar
    atributos directamente.
    """
    fields = {
        "id": user.id,
        "email": user.email,
        "password": user.password,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "handicap": user.handicap,
        "handicap_updated_at": user.handicap_updated_at,
        "created_at": user.created_at,
        "updated_at": user.updated_at,
        "email_verified": user.email_verified,
        "verification_token": user.verification_token,
        "country_code": user.country_code,
        "password_reset_token": user.password_reset_token,
        "reset_token_expires_at": user.reset_token_expires_at,
        "failed_login_attempts": user.failed_login_attempts,
        "locked_until": user.locked_until,
        "is_admin": user.is_admin,
        "gender": user.gender,
    }
    fields.update(overrides)
    return User(**fields)


class TestGeneratePasswordResetToken:
    """Tests para el método generate_password_reset_token()"""

    def test_generate_password_reset_token_creates_valid_token(self, sample_user_data):
        """
        Test: Generar token de reseteo válido
        Given: Usuario existente sin token previo
        When: Se llama a generate_password_reset_token()
        Then: Se genera un token URL-safe de 32 bytes, se establece expiración 24h,
              y se guarda su hash
        """
        # Arrange
        user = User.create(
            first_name=sample_user_data["name"],
            last_name=sample_user_data["surname"],
            email_str=sample_user_data["email"],
            plain_password="CurrentPassword123!",
        )

        # Act
        token = user.generate_password_reset_token()

        # Assert
        # 1. Verificar que se generó un token no vacío
        assert token is not None
        assert len(token) > 0
        assert isinstance(token, str)

        # 2. Verificar que el token es URL-safe (no contiene caracteres especiales problemáticos)
        # secrets.token_urlsafe() genera tokens con caracteres [A-Za-z0-9_-]
        assert all(c.isalnum() or c in ["-", "_"] for c in token)

        # 3. Se guarda su hash, nunca el token: con un token fijo, el SHA-256 de ese
        #    texto (los tests no calculan el hash del token que devuelve)
        assert user.password_reset_token != token
        with patch.object(secrets, "token_urlsafe", return_value="enlace-fijo"):
            user.generate_password_reset_token()
        assert user.password_reset_token == hash_del_enlace("enlace-fijo")

        # 4. Verificar que se estableció la fecha de expiración (1 hora desde ahora, fase 3)
        assert user.reset_token_expires_at is not None
        # Verificar que la expiración está a una hora de ahora (tolerancia de 6 minutos)
        now = ahora_utc_sin_zona()
        expected_expiration = now + timedelta(hours=1)
        time_diff = abs((user.reset_token_expires_at - expected_expiration).total_seconds())
        assert time_diff < 360  # Menos de 6 minutos de diferencia

        # 5. Verificar que se actualizó updated_at
        assert user.updated_at is not None

    def test_generate_password_reset_token_overwrites_previous_token(self, sample_user_data):
        """
        Test: Generar nuevo token sobrescribe el anterior
        Given: Usuario con token previo no utilizado
        When: Se genera un nuevo token
        Then: El token anterior es reemplazado por el nuevo
        """
        # Arrange
        user = User.create(
            first_name=sample_user_data["name"],
            last_name=sample_user_data["surname"],
            email_str=sample_user_data["email"],
            plain_password="CurrentPassword123!",
        )

        # Tokens fijos: el hash esperado sale de un texto conocido, no del token
        with patch.object(
            secrets, "token_urlsafe", side_effect=["enlace-primero", "enlace-segundo"]
        ):
            # Generar primer token
            first_token = user.generate_password_reset_token()
            first_expiration = user.reset_token_expires_at

            # Act: Generar segundo token (simular solicitud duplicada)
            second_token = user.generate_password_reset_token()

        # Assert
        # 1. Los tokens son diferentes
        assert first_token != second_token

        # 2. El token actual es el segundo
        assert second_token == "enlace-segundo"
        assert user.password_reset_token == hash_del_enlace("enlace-segundo")

        # 3. La expiración se actualizó
        assert user.reset_token_expires_at != first_expiration
        assert user.reset_token_expires_at > first_expiration


class TestCanResetPassword:
    """Tests para el método can_reset_password()"""

    def test_can_reset_password_returns_true_with_valid_token(self, sample_user_data):
        """
        Test: Validar token válido y no expirado
        Given: Usuario con token recién generado
        When: Se valida el token correcto
        Then: Retorna True
        """
        # Arrange
        user = User.create(
            first_name=sample_user_data["name"],
            last_name=sample_user_data["surname"],
            email_str=sample_user_data["email"],
            plain_password="CurrentPassword123!",
        )
        user.generate_password_reset_token()
        enlace = user.password_reset_token  # el hash guardado del enlace

        # Act
        result = user.can_reset_password(enlace)

        # Assert
        assert result is True

    def test_can_reset_password_returns_false_with_invalid_token(self, sample_user_data):
        """
        Test: Validar token incorrecto
        Given: Usuario con token válido
        When: Se valida con un token diferente (incorrecto)
        Then: Retorna False (sin revelar información)
        """
        # Arrange
        user = User.create(
            first_name=sample_user_data["name"],
            last_name=sample_user_data["surname"],
            email_str=sample_user_data["email"],
            plain_password="CurrentPassword123!",
        )
        user.generate_password_reset_token()

        # Act
        result = user.can_reset_password(hash_del_enlace("wrong_token_12345"))

        # Assert
        assert result is False

    def test_can_reset_password_returns_false_with_expired_token(self, sample_user_data):
        """
        Test: Validar token expirado (> 1 hora)
        Given: Usuario con token expirado
        When: Se valida el token después de 25 horas
        Then: Retorna False
        """
        # Arrange
        user = User.create(
            first_name=sample_user_data["name"],
            last_name=sample_user_data["surname"],
            email_str=sample_user_data["email"],
            plain_password="CurrentPassword123!",
        )
        user.generate_password_reset_token()
        enlace = user.password_reset_token  # el hash guardado del enlace

        # Simular que pasaron 25 horas (token expirado)
        user = _rebuild_user(user, reset_token_expires_at=ahora_utc_sin_zona() - timedelta(hours=1))

        # Act
        result = user.can_reset_password(enlace)

        # Assert
        assert result is False

    def test_can_reset_password_raises_error_when_no_active_token(self, sample_user_data):
        """
        Test: Validar sin token activo
        Given: Usuario sin token de reseteo activo
        When: Se intenta validar un token
        Then: Lanza ValueError con mensaje específico
        """
        # Arrange
        user = User.create(
            first_name=sample_user_data["name"],
            last_name=sample_user_data["surname"],
            email_str=sample_user_data["email"],
            plain_password="CurrentPassword123!",
        )
        # No se genera ningún token

        # Act & Assert
        with pytest.raises(
            InvalidResetTokenError, match="No hay ninguna solicitud de reseteo de contraseña activa"
        ):
            user.can_reset_password(hash_del_enlace("any_token"))

    def test_can_reset_password_at_exact_expiration_boundary(self, sample_user_data):
        """
        Test: El límite de la caducidad, con la hora fijada
        Given: Usuario con token que caduca a una hora conocida
        When: Se valida justo en ese instante y un microsegundo después
        Then: En el instante aún vale (la caducidad incluye su último instante); después, no
        """
        # Arrange
        user = User.create(
            first_name=sample_user_data["name"],
            last_name=sample_user_data["surname"],
            email_str=sample_user_data["email"],
            plain_password="CurrentPassword123!",
        )
        user.generate_password_reset_token()
        enlace = user.password_reset_token  # el hash guardado del enlace

        caduca = ahora_utc_sin_zona()
        user = _rebuild_user(user, reset_token_expires_at=caduca)

        # Act / Assert: con la hora fijada, sin volver a leer el reloj
        assert user.can_reset_password(enlace, ahora=caduca) is True
        assert user.can_reset_password(enlace, ahora=caduca + timedelta(microseconds=1)) is False


class TestResetPassword:
    """Tests para el método reset_password()"""

    def test_reset_password_successfully_changes_password(self, sample_user_data):
        """
        Test: Resetear contraseña exitosamente
        Given: Usuario con token válido
        When: Se llama a reset_password() con token correcto y nueva contraseña
        Then: La contraseña cambia y el token se invalida
        """
        # Arrange
        user = User.create(
            first_name=sample_user_data["name"],
            last_name=sample_user_data["surname"],
            email_str=sample_user_data["email"],
            plain_password="OldPassword123!",
        )
        old_password_hash = user.password.hashed_value
        user.generate_password_reset_token()
        enlace = user.password_reset_token  # el hash guardado del enlace

        # Act
        new_password = "NewSecurePassword456!"
        user.reset_password(hash_del_enlace_pedido=enlace, new_password=new_password)

        # Assert
        # 1. La contraseña cambió (hash diferente)
        assert user.password.hashed_value != old_password_hash

        # 2. La nueva contraseña es válida (se puede verificar)
        assert user.password.verify(new_password)

        # 3. El token se invalidó (uso único)
        assert user.password_reset_token is None
        assert user.reset_token_expires_at is None

    def test_reset_password_raises_error_with_invalid_token(self, sample_user_data):
        """
        Test: Resetear contraseña con token inválido
        Given: Usuario con token válido
        When: Se intenta resetear con un token incorrecto
        Then: Lanza ValueError y la contraseña NO cambia
        """
        # Arrange
        user = User.create(
            first_name=sample_user_data["name"],
            last_name=sample_user_data["surname"],
            email_str=sample_user_data["email"],
            plain_password="OldPassword123!",
        )
        old_password_hash = user.password.hashed_value
        user.generate_password_reset_token()

        # Act & Assert
        with pytest.raises(ValueError, match="Token de reseteo inválido o expirado"):
            user.reset_password(
                hash_del_enlace_pedido=hash_del_enlace("wrong_token_xyz"),
                new_password="NewPassword456!",
            )

        # Verificar que la contraseña NO cambió
        assert user.password.hashed_value == old_password_hash

    def test_reset_password_raises_error_with_expired_token(self, sample_user_data):
        """
        Test: Resetear contraseña con token expirado
        Given: Usuario con token expirado (>24h)
        When: Se intenta resetear con el token expirado
        Then: Lanza ValueError y la contraseña NO cambia
        """
        # Arrange
        user = User.create(
            first_name=sample_user_data["name"],
            last_name=sample_user_data["surname"],
            email_str=sample_user_data["email"],
            plain_password="OldPassword123!",
        )
        old_password_hash = user.password.hashed_value
        user.generate_password_reset_token()
        enlace = user.password_reset_token  # el hash guardado del enlace

        # Simular expiración (hace 2 horas)
        user = _rebuild_user(user, reset_token_expires_at=ahora_utc_sin_zona() - timedelta(hours=2))

        # Act & Assert
        with pytest.raises(ValueError, match="Token de reseteo inválido o expirado"):
            user.reset_password(hash_del_enlace_pedido=enlace, new_password="NewPassword456!")

        # Verificar que la contraseña NO cambió
        assert user.password.hashed_value == old_password_hash

    def test_reset_password_raises_error_with_weak_password(self, sample_user_data):
        """
        Test: Resetear contraseña con contraseña débil (no cumple política)
        Given: Usuario con token válido
        When: Se intenta resetear con contraseña que no cumple la política de seguridad
        Then: Lanza error de validación del Password VO
        """
        # Arrange
        user = User.create(
            first_name=sample_user_data["name"],
            last_name=sample_user_data["surname"],
            email_str=sample_user_data["email"],
            plain_password="OldPassword123!",
        )
        user.generate_password_reset_token()
        enlace = user.password_reset_token  # el hash guardado del enlace

        # Act & Assert: Contraseña débil (sin mayúsculas, números, ni símbolos)
        # El error específico puede variar según qué requisito falle primero
        with pytest.raises(Exception):  # InvalidPasswordError o ValueError
            user.reset_password(
                hash_del_enlace_pedido=enlace,
                new_password="weakpassword",  # No cumple: mayúsculas, números, símbolos
            )

    def test_reset_password_invalidates_token_after_use(self, sample_user_data):
        """
        Test: Token se invalida después del primer uso (uso único)
        Given: Usuario con token válido
        When: Se resetea la contraseña exitosamente
        Then: El token se invalida y NO se puede usar una segunda vez
        """
        # Arrange
        user = User.create(
            first_name=sample_user_data["name"],
            last_name=sample_user_data["surname"],
            email_str=sample_user_data["email"],
            plain_password="OldPassword123!",
        )
        user.generate_password_reset_token()
        enlace = user.password_reset_token  # el hash guardado del enlace

        # Act: Primer reseteo (exitoso)
        user.reset_password(hash_del_enlace_pedido=enlace, new_password="NewPassword456!")

        # Assert: Segundo intento con el mismo token falla
        with pytest.raises(
            InvalidResetTokenError, match="No hay ninguna solicitud de reseteo de contraseña activa"
        ):
            user.reset_password(hash_del_enlace_pedido=enlace, new_password="AnotherPassword789!")

    def test_reset_password_updates_timestamp(self, sample_user_data):
        """
        Test: Resetear contraseña actualiza updated_at
        Given: Usuario con token válido
        When: Se resetea la contraseña
        Then: El campo updated_at se actualiza a la hora actual
        """
        # Arrange
        user = User.create(
            first_name=sample_user_data["name"],
            last_name=sample_user_data["surname"],
            email_str=sample_user_data["email"],
            plain_password="OldPassword123!",
        )
        user.generate_password_reset_token()
        enlace = user.password_reset_token  # el hash guardado del enlace
        old_updated_at = user.updated_at

        # Act: Esperar un pequeño momento para asegurar que el timestamp cambie
        import time

        time.sleep(0.01)  # 10ms
        user.reset_password(hash_del_enlace_pedido=enlace, new_password="NewPassword456!")

        # Assert
        assert user.updated_at > old_updated_at
