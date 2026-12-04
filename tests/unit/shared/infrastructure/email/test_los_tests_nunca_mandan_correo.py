"""
Los tests nunca mandan un correo de verdad, lleve lo que lleve el .env local (4 dic 2026).

Ese día los tests de integración mandaron correos reales (el aviso al buzón «[Cuenta]
Account deleted by its owner») con las claves de Mailgun, Resend y Brevo del .env. Como con
SENTRY_DSN, tests/conftest.py vacía las claves y fija el transporte antes de load_dotenv.
Aquí se comprueba, con la red cortada: si una pieza intentara salir, se apunta y falla.
"""

import os
from unittest.mock import MagicMock

import httpx
import pytest

from src.config.dependencies import get_buzon_de_la_app
from src.config.settings import settings
from src.modules.user.application.services.remata_el_borrado import (
    CuentaBorrada,
    PorQuien,
    RemataElBorrado,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.infrastructure.email.email_service import EmailService
from src.shared.infrastructure.email.envio_de_correo import (
    MailgunTransport,
    crea_el_envio,
    envio_de_la_app,
)

CLAVES_DE_CORREO = ("MAILGUN_API_KEY", "RESEND_API_KEY", "BREVO_API_KEY")


@pytest.fixture
def salidas_a_la_red(monkeypatch):
    """Corta la red de httpx y apunta cada intento: la lista debe quedar vacía."""
    intentos: list[str] = []

    async def _sin_red(self, request, **kwargs):
        intentos.append(str(request.url))
        raise httpx.ConnectError("Network blocked in this test")

    monkeypatch.setattr(httpx.AsyncClient, "send", _sin_red)
    return intentos


@pytest.mark.parametrize("clave", CLAVES_DE_CORREO)
def test_the_test_suite_has_no_mail_provider_key(clave):
    """
    Given: Los tests (conftest.py), con lo que lleve el .env local
    When: Se mira la clave del proveedor en el entorno
    Then: Vacía: ningún proveedor puede mandar nada
    """
    assert os.environ.get(clave) == ""


def test_the_test_suite_sends_through_mailgun_not_the_local_mailpit():
    """
    Given: Los tests
    When: Se mira el transporte
    Then: mailgun (sin clave): nunca el Mailpit del Kind, que sí recibiría el correo
    """
    assert os.environ.get("EMAIL_TRANSPORT") == "mailgun"
    assert settings.MAILGUN_API_KEY == ""


@pytest.mark.parametrize("envio", [envio_de_la_app, lambda: crea_el_envio(os.environ)])
def test_the_app_sender_has_no_key_and_no_backups(envio):
    """
    Given: El envío de la app en los tests (el del proceso y uno recién hecho)
    When: Se mira qué lleva
    Then: Mailgun sin clave y ningún respaldo (Resend y Brevo, None sin clave)
    """
    hecho = envio()

    assert isinstance(hecho.primario, MailgunTransport)
    assert hecho.primario._api_key == ""
    assert hecho.resend is None
    assert hecho.brevo is None


async def test_the_app_mailbox_never_reaches_the_network(salidas_a_la_red):
    """
    Given: El buzón de la app tal como lo crea la dependencia (sin mock)
    When: Manda un aviso
    Then: False y ningún intento de salir a la red
    """
    enviado = await get_buzon_de_la_app().send(subject="S", text="T", reply_to=None)

    assert enviado is False
    assert salidas_a_la_red == []


async def test_the_account_deletion_notices_never_reach_the_network(salidas_a_la_red):
    """
    Given: Rematar un borrado con el servicio de correo y el buzón de verdad (sin mock)
    When: Avisa al usuario y al buzón («[Cuenta] Account deleted by its owner»)
    Then: Ninguno sale a la red
    """
    remata = RemataElBorrado(
        email_service=EmailService(),
        buzon=get_buzon_de_la_app(),
        security_audit=MagicMock(),
    )
    borrada = CuentaBorrada(
        user_id=UserId.generate(), destino="ana@example.com", nombre="Ana", borradas={}
    )

    await remata.remata(borrada, por=PorQuien.DUENO)

    assert salidas_a_la_red == []
