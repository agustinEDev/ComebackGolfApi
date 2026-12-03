"""
La configuración de los avisos al móvil (ADR-063): cuándo están encendidos y qué se
comprueba al arrancar fuera de desarrollo, como «Iniciar sesión con Apple».

- APNs (iOS): APNS_KEY_ID, APNS_PRIVATE_KEY (una .p8 EC P-256), APPLE_TEAM_ID y
  APPLE_BUNDLE_ID. Sin APNS_KEY_ID ni APNS_PRIVATE_KEY no hay APNs (las dos de Apple
  pueden estar por «Iniciar sesión con Apple»); con alguna, todas y bien escritas.
- FCM (Android): FCM_SERVICE_ACCOUNT_JSON, un JSON de cuenta de servicio.
- Fuera de desarrollo, una configuración a medias o mal escrita no arranca; en
  desarrollo, ese proveedor queda apagado. Los mensajes nombran la variable, nunca su
  valor.
"""

import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from src.config.arranque_seguro import comprueba_la_configuracion_de_seguridad
from src.config.configuracion_de_push import (
    ConfiguracionDePush,
    comprueba_la_configuracion_de_push,
)
from src.modules.user.domain.value_objects.push_token import PushPlatform
from tests.unit.config.test_arranque_seguro import PRODUCCION


def _pem(clave) -> str:
    return clave.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


PEM_P256 = _pem(ec.generate_private_key(ec.SECP256R1()))
APNS = {
    "APNS_KEY_ID": "ABC123DEFG",
    "APNS_PRIVATE_KEY": PEM_P256,
    "APPLE_TEAM_ID": "TEAM123456",
    "APPLE_BUNDLE_ID": "com.comebackgolf.app",
}
CLAVE_RSA = _pem(rsa.generate_private_key(public_exponent=65537, key_size=2048))
CUENTA = {
    "type": "service_account",
    "project_id": "comeback-golf",
    "private_key": CLAVE_RSA,
    "client_email": "push@comeback-golf.iam.gserviceaccount.com",
}
FCM = {"FCM_SERVICE_ACCOUNT_JSON": json.dumps(CUENTA)}


def test_push_without_any_variable_is_off():
    """
    Given: Ninguna variable de APNs ni de FCM
    When: Se lee la configuración
    Then: Apagados, y arrancar no se queja
    """
    assert ConfiguracionDePush.desde({}).activado is False
    comprueba_la_configuracion_de_push({})


def test_push_with_only_sign_in_with_apple_variables_is_off_without_error():
    """
    Given: APPLE_TEAM_ID y APPLE_BUNDLE_ID (los de «Iniciar sesión con Apple»), sin APNS_*
    When: Se lee y se comprueba
    Then: APNs apagado, sin error
    """
    entorno = {"APPLE_TEAM_ID": "TEAM123456", "APPLE_BUNDLE_ID": "com.comebackgolf.app"}

    comprueba_la_configuracion_de_push(entorno)
    assert ConfiguracionDePush.desde(entorno).apns is False


def test_push_with_all_apns_variables_is_on_for_ios():
    """
    Given: Las cuatro variables de APNs, bien escritas
    When: Se lee la configuración
    Then: Encendidos, solo para iOS
    """
    config = ConfiguracionDePush.desde(APNS)

    comprueba_la_configuracion_de_push(APNS)
    assert config.activado is True
    assert (config.apns, config.fcm) == (True, False)
    assert config.plataformas == frozenset({PushPlatform.IOS})


def test_push_with_one_line_apns_key_is_accepted():
    """
    Given: La .p8 en una línea con «\\n» literales, como llega de Render
    When: Se lee
    Then: Vale
    """
    en_una_linea = PEM_P256.strip().replace("\n", "\\n")

    assert ConfiguracionDePush.desde({**APNS, "APNS_PRIVATE_KEY": en_una_linea}).apns is True


@pytest.mark.parametrize("falta", sorted(APNS))
def test_push_with_part_of_apns_does_not_start_and_is_off_in_development(falta):
    """
    Given: Las variables de APNs con una sin poner
    When: Se comprueba al arrancar / se lee en desarrollo
    Then: RuntimeError que la nombra / APNs apagado
    """
    entorno = {**APNS, falta: ""}

    with pytest.raises(RuntimeError, match=falta):
        comprueba_la_configuracion_de_push(entorno)
    assert ConfiguracionDePush.desde(entorno).apns is False


@pytest.mark.parametrize(
    ("variable", "valor"),
    [
        ("APNS_KEY_ID", "abc"),
        ("APPLE_TEAM_ID", "equipo"),
        ("APPLE_BUNDLE_ID", "no es un bundle"),
        ("APNS_PRIVATE_KEY", "basura-de-clave"),
        ("APNS_PRIVATE_KEY", _pem(rsa.generate_private_key(public_exponent=65537, key_size=2048))),
        ("APNS_PRIVATE_KEY", _pem(ec.generate_private_key(ec.SECP384R1()))),
    ],
)
def test_push_with_badly_written_apns_does_not_start(variable, valor):
    """
    Given: Una variable de APNs mal escrita (la clave no EC P-256, un id que no es de Apple)
    When: Se comprueba al arrancar / se lee en desarrollo
    Then: RuntimeError que la nombra sin su valor / APNs apagado
    """
    entorno = {**APNS, variable: valor}

    with pytest.raises(RuntimeError, match=variable) as error:
        comprueba_la_configuracion_de_push(entorno)
    assert valor not in str(error.value)
    assert ConfiguracionDePush.desde(entorno).apns is False


def test_push_with_fcm_service_account_is_on_for_android():
    """
    Given: Una cuenta de servicio de Firebase válida
    When: Se lee la configuración
    Then: Encendidos, solo para Android
    """
    config = ConfiguracionDePush.desde(FCM)

    comprueba_la_configuracion_de_push(FCM)
    assert (config.apns, config.fcm) == (False, True)
    assert config.plataformas == frozenset({PushPlatform.ANDROID})


@pytest.mark.parametrize(
    "valor",
    [
        "{no es json",
        "[]",
        json.dumps({**CUENTA, "type": "authorized_user"}),
        *(json.dumps({k: v for k, v in CUENTA.items() if k != campo}) for campo in CUENTA),
        json.dumps({**CUENTA, "client_email": ""}),
        # Una clave que no es RSA, o que no se puede leer
        json.dumps({**CUENTA, "private_key": PEM_P256}),
        json.dumps(
            {
                **CUENTA,
                "private_key": "-----BEGIN PRIVATE KEY-----\nsecreta\n-----END PRIVATE KEY-----\n",
            }
        ),
    ],
)
def test_push_with_bad_fcm_service_account_does_not_start(valor):
    """
    Given: FCM_SERVICE_ACCOUNT_JSON que no es JSON, no es un objeto, no es una cuenta de
           servicio, le falta un campo (type, project_id, private_key, client_email) o su
           clave no es una RSA que se pueda leer
    When: Se comprueba al arrancar / se lee en desarrollo
    Then: RuntimeError que nombra la variable sin su valor / FCM apagado
    """
    with pytest.raises(RuntimeError, match="FCM_SERVICE_ACCOUNT_JSON") as error:
        comprueba_la_configuracion_de_push({"FCM_SERVICE_ACCOUNT_JSON": valor})
    assert "secreta" not in str(error.value)
    assert "PRIVATE KEY" not in str(error.value)
    assert ConfiguracionDePush.desde({"FCM_SERVICE_ACCOUNT_JSON": valor}).fcm is False


def test_push_both_providers_are_on_for_both_platforms():
    """Given: APNs y FCM bien / Then: las dos plataformas."""
    config = ConfiguracionDePush.desde({**APNS, **FCM})

    assert config.plataformas == frozenset({PushPlatform.IOS, PushPlatform.ANDROID})


def test_security_check_at_startup_refuses_bad_push_config():
    """
    Given: Producción con una cuenta de FCM mal escrita
    When: Se comprueba la configuración al arrancar
    Then: RuntimeError: no arranca
    """
    with pytest.raises(RuntimeError, match="FCM_SERVICE_ACCOUNT_JSON"):
        comprueba_la_configuracion_de_seguridad(
            {**PRODUCCION, "FCM_SERVICE_ACCOUNT_JSON": "{no es json"}
        )


def test_push_config_repr_never_shows_the_secrets():
    """
    Given: Una configuración con la clave de APNs y la cuenta de servicio
    When: Se pinta (un log)
    Then: No salen
    """
    config = ConfiguracionDePush.desde({**APNS, **FCM})

    assert "PRIVATE KEY" not in repr(config)
    assert "secreta" not in repr(config)


@pytest.mark.parametrize(
    ("de_apple", "valor"),
    [
        ("APPLE_KEY_ID", APNS["APNS_KEY_ID"]),
        ("APPLE_PRIVATE_KEY", PEM_P256),
        # La misma, en una línea como en Render: sigue siendo la misma clave
        ("APPLE_PRIVATE_KEY", PEM_P256.strip().replace("\n", "\\n")),
    ],
)
def test_push_with_the_sign_in_with_apple_key_does_not_start(de_apple, valor):
    """
    Given: APNs con la misma clave (id o .p8) que «Iniciar sesión con Apple»
    When: Se comprueba al arrancar / se lee en desarrollo
    Then: RuntimeError (APNs lleva una clave solo suya: revocar una no puede tumbar la
          otra) / APNs apagado
    """
    entorno = {**APNS, de_apple: valor}

    with pytest.raises(RuntimeError, match="APNS_"):
        comprueba_la_configuracion_de_push(entorno)
    assert ConfiguracionDePush.desde(entorno).apns is False
