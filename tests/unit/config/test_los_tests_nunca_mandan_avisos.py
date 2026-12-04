"""
Los tests nunca mandan un aviso al móvil de verdad, lleve lo que lleve el .env local.

Como con el correo (4 dic 2026) y con SENTRY_DSN, tests/conftest.py vacía las claves de
APNs y FCM antes de que settings las lea: settings.PUSH sin proveedor, nada se encola ni
se envía. Aquí se comprueba, con la red cortada: si el envío intentara salir, se apunta y
falla. Los tests que necesitan los avisos encendidos se ponen su ConfiguracionDePush.
"""

import os

import pytest

from src.config.envio_de_avisos import envio_activado, sender_de
from src.config.settings import settings
from src.modules.user.application.ports.push_sender_port import MensajePush, ResultadoDelEnvio
from src.modules.user.domain.value_objects.push_token import PushToken

# Su propia lista, a propósito: independiente de conftest.py, para pillar un olvido allí
CLAVES_DE_PUSH = ("APNS_KEY_ID", "APNS_PRIVATE_KEY", "FCM_SERVICE_ACCOUNT_JSON")


@pytest.mark.parametrize("clave", CLAVES_DE_PUSH)
def test_the_test_suite_has_no_push_provider_key(clave):
    """
    Given: Los tests (conftest.py), con lo que lleve el .env local
    When: Se mira la clave del proveedor en el entorno
    Then: Vacía
    """
    assert os.environ.get(clave) == ""


def test_the_test_suite_has_push_off():
    """
    Given: La configuración de la app en los tests
    When: Se mira settings.PUSH
    Then: Sin APNs ni FCM: ninguna plataforma, nada se encola
    """
    assert settings.PUSH.activado is False
    assert settings.PUSH.plataformas == frozenset()


def test_the_push_sender_would_not_start_even_outside_the_tests():
    """
    Given: La configuración de los avisos de los tests
    When: Se pregunta si arrancaría el envío fuera de los tests (sin TESTING)
    Then: No: no hay proveedor, sin depender de TESTING
    """
    assert envio_activado({}, settings.PUSH) is False


@pytest.mark.parametrize(
    "token",
    [
        PushToken.crear("IOS", "ab" * 32, "production"),
        PushToken.crear("ANDROID", "fcm-token_1:APA91" + "x" * 30, None),
    ],
    ids=["ios", "android"],
)
async def test_the_app_push_sender_never_reaches_the_network(salidas_a_la_red, token):
    """
    Given: El envío de avisos tal como lo monta la app (sender_de(settings.PUSH))
    When: Se le pide mandar un aviso a un móvil
    Then: No acepta la plataforma, FAILED, y ningún intento de salir a la red
    """
    sender = sender_de(settings.PUSH)

    entrega = await sender.envia(token, MensajePush(1, "Aviso", "/feed"))
    await sender.cierra()

    assert salidas_a_la_red == []
    assert sender.acepta(token.platform) is False
    assert entrega.resultado is ResultadoDelEnvio.FAILED
