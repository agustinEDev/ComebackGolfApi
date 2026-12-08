"""
La configuración de «Iniciar sesión con Apple» (ADR-060).

  A1 sin ninguna variable de Apple, fuera de desarrollo -> arranca (Apple apagado)
  A2 con todas bien -> arranca; con la clave con \\n literales también
  A3 a medias -> no arranca, y dice cuáles faltan (sin valores)
  A4 cada variable mal escrita -> no arranca, sin el valor en el mensaje
  A5 en desarrollo no se comprueba
  A6 apple_habilitado solo con todas
  A7 APPLE_TOKEN_KEY: base64 de 32 bytes, varias separadas por comas
"""

import base64

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from src.config.arranque_seguro import comprueba_la_configuracion_de_seguridad
from src.config.configuracion_de_apple import (
    VARIABLES_DE_APPLE,
    apple_configurado,
    claves_de_cifrado,
    normaliza_la_clave_privada,
)
from src.config.settings import Settings

CLAVE_BUENA = "k" * 48
PRODUCCION = {"ENVIRONMENT": "production", "SECRET_KEY": CLAVE_BUENA}


def _pem(clave) -> str:
    return clave.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


PEM_P256 = _pem(ec.generate_private_key(ec.SECP256R1()))
CLAVE_DE_CIFRADO = base64.b64encode(bytes(range(32))).decode()
APPLE = {
    "APPLE_TEAM_ID": "K3ZB78KK3A",
    "APPLE_KEY_ID": "QC6WS3TGJV",
    "APPLE_PRIVATE_KEY": PEM_P256,
    "APPLE_SERVICES_ID": "com.comebackgolf.signin",
    "APPLE_BUNDLE_ID": "com.comebackgolf.app",
    "APPLE_REDIRECT_URI": (
        "https://api.comebackgolf.com/api/v1/auth/apple/callback,"
        "https://api.otro-sitio.example/api/v1/auth/apple/callback"
    ),
    "APPLE_TOKEN_KEY": CLAVE_DE_CIFRADO,
}


def test_a1_production_without_apple_starts():
    """
    Given: Producción sin ninguna variable de Apple
    When: Se comprueba
    Then: Arranca: Apple apagado
    """
    comprueba_la_configuracion_de_seguridad(PRODUCCION)


def test_a2_production_with_full_apple_config_starts():
    """
    Given: Producción con todas las variables de Apple bien
    When: Se comprueba
    Then: Arranca
    """
    comprueba_la_configuracion_de_seguridad({**PRODUCCION, **APPLE})


def test_a2_production_with_escaped_newlines_in_key_starts():
    """
    Given: La .p8 en una sola línea con \\n literales y entre comillas (panel de Render)
    When: Se comprueba
    Then: Arranca: se normaliza
    """
    en_una_linea = '"' + PEM_P256.strip().replace("\n", "\\n") + '"'

    comprueba_la_configuracion_de_seguridad(
        {**PRODUCCION, **APPLE, "APPLE_PRIVATE_KEY": en_una_linea}
    )
    assert normaliza_la_clave_privada(en_una_linea) == PEM_P256


@pytest.mark.parametrize("falta", VARIABLES_DE_APPLE)
def test_a3_production_with_partial_apple_config_refuses_naming_the_missing(falta):
    """
    Given: Todas las variables de Apple menos una (o vacía)
    When: Se comprueba
    Then: No arranca; el mensaje nombra la que falta y no lleva valores
    """
    entorno = {**PRODUCCION, **APPLE, falta: "  "}

    with pytest.raises(RuntimeError) as error:
        comprueba_la_configuracion_de_seguridad(entorno)

    assert falta in str(error.value)
    # Dice que está a medias, no que la que falta está mal escrita
    assert "a medias" in str(error.value)
    for valor in (PEM_P256.strip()[40:80], CLAVE_DE_CIFRADO):
        assert valor not in str(error.value)


@pytest.mark.parametrize(
    ("variable", "valor"),
    [
        ("APPLE_TEAM_ID", "k3zb78kk3a"),
        ("APPLE_TEAM_ID", "K3ZB78KK3"),
        ("APPLE_KEY_ID", "QC6WS3TGJV1"),
        ("APPLE_SERVICES_ID", "signin"),
        ("APPLE_BUNDLE_ID", "com comebackgolf app"),
        ("APPLE_BUNDLE_ID", "com.comebackgolf.signin"),  # el mismo que el Services ID
        ("APPLE_REDIRECT_URI", "http://api.comebackgolf.com/api/v1/auth/apple/callback"),
        ("APPLE_REDIRECT_URI", "https://api.comebackgolf.com/api/v1/auth/google/callback"),
        ("APPLE_REDIRECT_URI", "https://api.comebackgolf.com/api/v1/auth/apple/callback?x=1"),
        ("APPLE_REDIRECT_URI", "https://u:p@api.comebackgolf.com/api/v1/auth/apple/callback"),
        ("APPLE_REDIRECT_URI", "https://api.comebackgolf.com:8443/api/v1/auth/apple/callback"),
        ("APPLE_REDIRECT_URI", "https:///api/v1/auth/apple/callback"),
        ("APPLE_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----basura"),
        ("APPLE_PRIVATE_KEY", _pem(ec.generate_private_key(ec.SECP384R1()))),
        ("APPLE_PRIVATE_KEY", _pem(rsa.generate_private_key(public_exponent=65537, key_size=2048))),
        ("APPLE_TOKEN_KEY", "no-es-base64!"),
        ("APPLE_TOKEN_KEY", base64.b64encode(b"x" * 16).decode()),
        ("APPLE_TOKEN_KEY", f"{CLAVE_DE_CIFRADO},{base64.b64encode(b'x' * 31).decode()}"),
        # Solo comas: puesta, pero sin ninguna entrada
        ("APPLE_REDIRECT_URI", ","),
        ("APPLE_REDIRECT_URI", " , , "),
        ("APPLE_TOKEN_KEY", ","),
    ],
)
def test_a4_production_with_malformed_apple_variable_refuses_without_value(variable, valor):
    """
    Given: Una variable de Apple mal escrita
    When: Se comprueba
    Then: No arranca; el mensaje nombra la variable y no su valor
    """
    with pytest.raises(RuntimeError) as error:
        comprueba_la_configuracion_de_seguridad({**PRODUCCION, **APPLE, variable: valor})

    mensaje = str(error.value)
    assert variable in mensaje
    if len(valor) > 12:
        assert valor not in mensaje


def test_a5_development_with_partial_apple_config_starts():
    """
    Given: Desarrollo con Apple a medias
    When: Se comprueba
    Then: Arranca: en desarrollo no se mira (Apple queda apagado)
    """
    comprueba_la_configuracion_de_seguridad({"ENVIRONMENT": "development", "APPLE_TEAM_ID": "x"})


def test_a6_apple_configurado_only_with_every_variable():
    """
    Given: Todas, todas menos una, ninguna
    When: Se pregunta si Apple está configurado
    Then: Solo con todas
    """
    assert apple_configurado(APPLE) is True
    assert apple_configurado({**APPLE, "APPLE_TOKEN_KEY": ""}) is False
    assert apple_configurado({}) is False


def test_a6_settings_apple_habilitado_only_with_every_variable():
    """
    Given: Unos settings con todas las variables de Apple, y luego sin una
    When: Se pregunta si Apple está habilitado
    Then: Solo con todas (una de espacios no cuenta)
    """
    ajustes = Settings()
    for nombre, valor in APPLE.items():
        setattr(ajustes, nombre, valor)

    assert ajustes.apple_habilitado is True
    ajustes.APPLE_KEY_ID = "   "
    assert ajustes.apple_habilitado is False


def test_a6_settings_and_startup_share_one_rule(monkeypatch):
    """
    Given: Los settings y la comprobación de arranque
    When: Se pregunta si Apple está activado
    Then: Los settings preguntan a la misma regla (apple_utilizable), no a una copia
    """
    from src.config import settings as modulo

    preguntas = []
    monkeypatch.setattr(
        modulo, "apple_utilizable", lambda entorno: preguntas.append(dict(entorno)) or True
    )

    assert Settings().apple_habilitado is True
    assert preguntas and set(preguntas[0]) == set(VARIABLES_DE_APPLE)


def test_a7_token_key_with_two_entries_gives_both_in_order():
    """
    Given: Dos claves separadas por comas
    When: Se leen
    Then: Las dos, en su orden, de 32 bytes
    """
    otra = base64.b64encode(bytes(range(1, 33))).decode()

    claves = claves_de_cifrado(f"{otra}, {CLAVE_DE_CIFRADO}")

    assert claves == [bytes(range(1, 33)), bytes(range(32))]


@pytest.mark.parametrize(
    ("variable", "valor"),
    [
        ("APPLE_TOKEN_KEY", "no-es-base64!"),
        ("APPLE_TOKEN_KEY", ","),
        ("APPLE_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----basura"),
        ("APPLE_REDIRECT_URI", "http://localhost:8000/api/v1/auth/apple/callback"),
    ],
)
def test_a8_development_with_malformed_apple_leaves_apple_disabled(caplog, variable, valor):
    """
    Given: Desarrollo (donde el arranque no comprueba Apple) con todas las variables
           puestas y una mal escrita
    When: Se pregunta si Apple está activado
    Then: No lo está (Apple apagado, Google sigue igual), y el log dice qué variable, sin
          su valor
    """
    ajustes = Settings()
    for nombre, bueno in APPLE.items():
        setattr(ajustes, nombre, bueno)
    setattr(ajustes, variable, valor)

    with caplog.at_level("WARNING"):
        assert ajustes.apple_habilitado is False

    assert variable in caplog.text
    if len(valor) > 12:
        assert valor not in caplog.text


def test_a8_get_cifrado_with_malformed_key_returns_none_without_raising(monkeypatch):
    """
    Given: Apple con todas las variables y APPLE_TOKEN_KEY mal escrita (desarrollo)
    When: Se pide el cifrado (lo pide también el acceso con Google)
    Then: None, sin lanzar: el acceso con Google no se rompe por Apple
    """
    from src.config.dependencies import comun

    for nombre, bueno in APPLE.items():
        monkeypatch.setattr(comun.settings, nombre, bueno)
    monkeypatch.setattr(comun.settings, "APPLE_TOKEN_KEY", "no-es-base64!")

    assert comun.get_cifrado_de_secretos() is None


def test_a8_get_cifrado_with_good_config_returns_cipher(monkeypatch):
    """
    Given: Apple con todas las variables bien
    When: Se pide el cifrado
    Then: Lo hay
    """
    from src.config.dependencies import comun

    for nombre, bueno in APPLE.items():
        monkeypatch.setattr(comun.settings, nombre, bueno)

    assert comun.get_cifrado_de_secretos() is not None


def test_a9_production_with_only_the_ids_shared_with_apns_starts():
    """
    Given: Producción solo con APPLE_TEAM_ID y APPLE_BUNDLE_ID (los que comparte con APNs,
           ADR-063), sin ninguna variable propia de «Iniciar sesión con Apple»
    When: Se comprueba
    Then: Arranca: Apple no está configurado, no a medias
    """
    comprueba_la_configuracion_de_seguridad(
        {
            **PRODUCCION,
            "APPLE_TEAM_ID": APPLE["APPLE_TEAM_ID"],
            "APPLE_BUNDLE_ID": APPLE["APPLE_BUNDLE_ID"],
        }
    )


@pytest.mark.parametrize(
    "propia",
    [
        "APPLE_SERVICES_ID",
        "APPLE_KEY_ID",
        "APPLE_PRIVATE_KEY",
        "APPLE_REDIRECT_URI",
        "APPLE_TOKEN_KEY",
    ],
)
def test_a9_production_with_one_own_apple_variable_and_the_shared_ids_refuses(propia):
    """
    Given: Producción con los ids compartidos con APNs y UNA variable propia de Apple
    When: Se comprueba
    Then: No arranca: Apple está a medias
    """
    entorno = {
        **PRODUCCION,
        "APPLE_TEAM_ID": APPLE["APPLE_TEAM_ID"],
        "APPLE_BUNDLE_ID": APPLE["APPLE_BUNDLE_ID"],
        propia: APPLE[propia],
    }

    with pytest.raises(RuntimeError, match="a medias"):
        comprueba_la_configuracion_de_seguridad(entorno)
