"""
Tests del Value Object PushToken (ADR-063): el token de avisos de un dispositivo.

Casos de la tabla aprobada (3 dic 2026):
- 4. Plataforma desconocida, token vacío o de más de 1024 caracteres: no vale.
- 9. El token nunca sale en un log: su repr no lo enseña.
"""

import pytest

from src.modules.user.domain.value_objects.push_token import (
    MAX_LONGITUD_DEL_TOKEN,
    ApnsEnvironment,
    PushPlatform,
    PushToken,
    PushTokenInvalidoError,
)

TOKEN_DE_IOS = "a1b2c3d4" * 8
TOKEN_DE_ANDROID = "fcm-Token_1:APA91bH" + "x" * 40


class TestPushToken:
    def test_create_ios_token_with_environment_keeps_it(self):
        """
        Given: Un token de iOS con su entorno de APNs
        When: Se crea el PushToken
        Then: Guarda la plataforma, el token y el entorno
        """
        token = PushToken.crear("IOS", TOKEN_DE_IOS, "sandbox")

        assert token.platform is PushPlatform.IOS
        assert token.value == TOKEN_DE_IOS
        assert token.apns_environment is ApnsEnvironment.SANDBOX

    def test_create_ios_token_without_environment_defaults_to_production(self):
        """
        Given: Un token de iOS sin entorno
        When: Se crea el PushToken
        Then: El entorno es el de producción (la app de la tienda)
        """
        token = PushToken.crear("IOS", TOKEN_DE_IOS, None)

        assert token.apns_environment is ApnsEnvironment.PRODUCTION

    def test_create_android_token_has_no_environment(self):
        """
        Given: Un token de Android sin entorno
        When: Se crea el PushToken
        Then: No lleva entorno de APNs
        """
        token = PushToken.crear("ANDROID", TOKEN_DE_ANDROID, None)

        assert token.platform is PushPlatform.ANDROID
        assert token.apns_environment is None

    def test_create_android_token_with_apns_environment_is_rejected(self):
        """
        Given: Un token de Android que trae entorno de APNs
        When: Se crea el PushToken
        Then: No vale: el entorno es solo de iOS
        """
        with pytest.raises(PushTokenInvalidoError):
            PushToken.crear("ANDROID", TOKEN_DE_ANDROID, "production")

    @pytest.mark.parametrize("plataforma", ["WEB", "ios", "", "WINDOWS"])
    def test_create_with_unknown_platform_is_rejected(self, plataforma):
        """
        Given: Una plataforma que no es IOS ni ANDROID
        When: Se crea el PushToken
        Then: No vale
        """
        with pytest.raises(PushTokenInvalidoError):
            PushToken.crear(plataforma, TOKEN_DE_IOS, None)

    def test_create_with_unknown_apns_environment_is_rejected(self):
        """
        Given: Un entorno de APNs que no es production ni sandbox
        When: Se crea el PushToken
        Then: No vale
        """
        with pytest.raises(PushTokenInvalidoError):
            PushToken.crear("IOS", TOKEN_DE_IOS, "development")

    @pytest.mark.parametrize("vacio", ["", "   "])
    def test_create_with_empty_token_is_rejected(self, vacio):
        """
        Given: Un token vacío o solo con espacios
        When: Se crea el PushToken
        Then: No vale
        """
        with pytest.raises(PushTokenInvalidoError):
            PushToken.crear("IOS", vacio, None)

    def test_create_with_token_at_the_limit_is_accepted(self):
        """
        Given: Un token de exactamente 1024 caracteres
        When: Se crea el PushToken
        Then: Vale
        """
        token = PushToken.crear("ANDROID", "a" * MAX_LONGITUD_DEL_TOKEN, None)

        assert len(token.value) == 1024

    def test_create_with_token_over_the_limit_is_rejected(self):
        """
        Given: Un token de 1025 caracteres
        When: Se crea el PushToken
        Then: No vale
        """
        with pytest.raises(PushTokenInvalidoError):
            PushToken.crear("ANDROID", "a" * (MAX_LONGITUD_DEL_TOKEN + 1), None)

    @pytest.mark.parametrize(
        "raro", ["abc def", "abc\ndef", "abc\n", "abc<script>", "tok;en", "ñandú"]
    )
    def test_create_with_characters_outside_the_alphabet_is_rejected(self, raro):
        """
        Given: Un token con espacios, saltos de línea u otros caracteres que ni APNs
            ni FCM usan
        When: Se crea el PushToken
        Then: No vale (no se guarda nada que pueda romper una cabecera o un log)
        """
        with pytest.raises(PushTokenInvalidoError):
            PushToken.crear("ANDROID", raro, None)

    def test_repr_never_shows_the_token(self):
        """
        Given: Un PushToken
        When: Se pinta con repr o str (un log, una excepción)
        Then: El token no aparece
        """
        token = PushToken.crear("IOS", TOKEN_DE_IOS, None)

        assert TOKEN_DE_IOS not in repr(token)
        assert TOKEN_DE_IOS not in str(token)

    def test_error_message_never_shows_the_token(self):
        """
        Given: Un token que no vale
        When: Se rechaza
        Then: El mensaje del error no lo repite
        """
        malo = "secreto con espacios"
        with pytest.raises(PushTokenInvalidoError) as error:
            PushToken.crear("ANDROID", malo, None)

        assert malo not in str(error.value)
