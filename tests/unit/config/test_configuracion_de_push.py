"""
Cuándo están encendidos los avisos (ADR-063, caso 5 de la tabla).

Encendidos con APNs (APNS_KEY_ID, APNS_PRIVATE_KEY y APPLE_TEAM_ID) o con FCM
(FCM_SERVICE_ACCOUNT_JSON); apagados sin ninguno. Apagados, las rutas de los tokens
responden 404.
"""

import pytest

from src.config.configuracion_de_push import ConfiguracionDePush
from src.modules.user.domain.value_objects.push_token import PushPlatform


def test_push_without_any_variable_is_off():
    """
    Given: Ninguna variable de APNs ni de FCM
    When: Se lee la configuración
    Then: Los avisos están apagados
    """
    assert ConfiguracionDePush.desde({}).activado is False


APNS = {"APNS_KEY_ID": "ABC123DEFG", "APNS_PRIVATE_KEY": "pem", "APPLE_TEAM_ID": "TEAM123456"}


def test_push_with_apns_key_id_private_key_and_team_is_on():
    """
    Given: APNS_KEY_ID, APNS_PRIVATE_KEY y APPLE_TEAM_ID
    When: Se lee la configuración
    Then: Encendidos, solo para iOS
    """
    config = ConfiguracionDePush.desde(APNS)

    assert config.activado is True
    assert config.apns is True
    assert config.fcm is False
    assert config.plataformas == frozenset({PushPlatform.IOS})


@pytest.mark.parametrize(
    "entorno",
    [
        {"APNS_KEY_ID": "ABC123DEFG"},
        {"APNS_PRIVATE_KEY": "pem"},
        {**APNS, "APNS_KEY_ID": "  "},
        {**APNS, "APPLE_TEAM_ID": ""},
    ],
)
def test_push_with_part_of_apns_is_off(entorno):
    """
    Given: Solo parte de las variables de APNs (o una en blanco): sin el Team ID no se
           puede firmar el JWT del proveedor
    When: Se lee la configuración
    Then: Apagados
    """
    assert ConfiguracionDePush.desde(entorno).activado is False


def test_push_with_fcm_service_account_is_on():
    """
    Given: FCM_SERVICE_ACCOUNT_JSON
    When: Se lee la configuración
    Then: Encendidos, por FCM
    """
    config = ConfiguracionDePush.desde({"FCM_SERVICE_ACCOUNT_JSON": '{"type": "x"}'})

    assert config.activado is True
    assert config.fcm is True
    assert config.apns is False
    assert config.plataformas == frozenset({PushPlatform.ANDROID})


def test_push_config_repr_never_shows_the_secrets():
    """
    Given: Una configuración con la clave de APNs y la cuenta de servicio
    When: Se pinta (un log)
    Then: No salen
    """
    config = ConfiguracionDePush.desde(
        {
            "APNS_KEY_ID": "ABC123DEFG",
            "APNS_PRIVATE_KEY": "clave-secreta",
            "FCM_SERVICE_ACCOUNT_JSON": "cuenta-secreta",
        }
    )

    assert "clave-secreta" not in repr(config)
    assert "cuenta-secreta" not in repr(config)
