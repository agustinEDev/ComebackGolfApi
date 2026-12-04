"""
Seguridad del envío de avisos al móvil (ADR-063, casos 13 y 14 de la tabla del 4 dic).

- S1. El log de una vuelta, del envío y de los adaptadores nunca lleva el token del
  dispositivo, el de acceso de Google ni el texto del aviso: solo cuentas y códigos.
- S2. Los hosts de Apple y Google son fijos: ni el token del dispositivo ni la cuenta de
  servicio eligen a dónde se conecta (sin SSRF).
- S3. Ningún texto lleva un correo ni un hándicap: los datos son de una lista cerrada.
"""

import json
import logging

import httpx
import pytest
import respx

from src.modules.user.application.ports.push_sender_port import MensajePush, ResultadoDelEnvio
from src.modules.user.application.services.envia_los_avisos import EnviaLosAvisos
from src.modules.user.application.services.textos_de_los_avisos import redacta
from src.modules.user.domain.value_objects.aviso_push import (
    CLAVES_PERMITIDAS,
    AvisoPush,
    AvisoPushInvalidoError,
    PushReason,
)
from src.modules.user.domain.value_objects.push_token import PushToken
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.external.apns_push_sender import ApnsPushSender
from src.modules.user.infrastructure.external.fcm_push_sender import (
    FcmConfiguracionInvalidaError,
    FcmPushSender,
)
from tests.ayudas_de_la_cola import con_reloj
from tests.unit.modules.user.application.services.test_envia_los_avisos import (
    MEDIODIA,
    NumeroFalso,
    Reloj,
    _escena,
)
from tests.unit.modules.user.infrastructure.external.test_push_senders import (
    CLAVE_EC,
    CUENTA,
    _pem,
)

pytestmark = pytest.mark.asyncio

SECRETO_DEL_DISPOSITIVO = "deadbeef" * 8
TEXTO = "Te han invitado a Torneo Secreto"


class SenderQueFalla:
    def __init__(self):
        self.llamadas = 0

    def acepta(self, plataforma):
        return True

    async def envia(self, token, mensaje):
        self.llamadas += 1
        raise RuntimeError(f"caído con {token.value} y {mensaje.cuerpo}")


async def test_s1_a_failing_pass_logs_no_device_nor_text(caplog):
    """
    S1. Given una alerta cuyo proveedor revienta con el token y el texto en el error
    When: Pasa la vuelta
    Then: El log no lleva ni el token ni el texto
    """
    uow, ana = await _escena(SECRETO_DEL_DISPOSITIVO)
    await con_reloj(uow.push_outbox, MEDIODIA).encola(
        [
            AvisoPush.alerta(
                ana.id, PushReason.INVITED_TO_TOURNAMENT, {"competition_name": "Torneo Secreto"}
            )
        ]
    )
    # El token de verdad, el guardado (el del test es su nombre)
    (guardado,) = await uow.push_tokens.find_for_user(ana.id)
    sender = SenderQueFalla()
    envio = EnviaLosAvisos(uow, sender, NumeroFalso(), reloj=Reloj(MEDIODIA))

    with caplog.at_level(logging.DEBUG):
        lease, avisos = await envio.reclama()
        await envio.procesa(lease, avisos)

    assert sender.llamadas == 1
    assert caplog.text
    assert guardado.value not in caplog.text
    assert "Torneo Secreto" not in caplog.text


@respx.mock
async def test_s1_providers_refusing_log_no_device_access_nor_text(caplog):
    """
    S1. Given APNs y FCM que rechazan el aviso con el token en su respuesta
    When: Se envía
    Then: El log no lleva el token del dispositivo, el de acceso ni el texto
    """
    respx.post(url__startswith="https://api.push.apple.com/").mock(
        return_value=httpx.Response(400, json={"reason": f"Bad {SECRETO_DEL_DISPOSITIVO}"})
    )
    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(200, json={"access_token": "ya29.SECRETO", "expires_in": 3599})
    )
    respx.post(url__startswith="https://fcm.googleapis.com/").mock(
        return_value=httpx.Response(
            500, json={"error": {"status": "INTERNAL", "message": SECRETO_DEL_DISPOSITIVO}}
        )
    )
    apns = ApnsPushSender("ABCDE12345", _pem(CLAVE_EC), "TEAM123456", "com.x.app")
    fcm = FcmPushSender(CUENTA)
    mensaje = MensajePush(1, TEXTO, "/feed")

    with caplog.at_level(logging.DEBUG):
        assert (
            await apns.envia(PushToken.crear("IOS", SECRETO_DEL_DISPOSITIVO, None), mensaje)
        ).resultado is ResultadoDelEnvio.FAILED
        assert (
            await fcm.envia(PushToken.crear("ANDROID", SECRETO_DEL_DISPOSITIVO, None), mensaje)
        ).resultado is ResultadoDelEnvio.FAILED

    for secreto in (SECRETO_DEL_DISPOSITIVO, "ya29.SECRETO", TEXTO):
        assert secreto not in caplog.text


@respx.mock
async def test_s2_apns_host_is_fixed_whatever_the_device_says():
    """
    S2. Given un token con aspecto de ruta o de host
    When: Se intenta crear o se envía uno válido
    Then: El token con «/» no vale; el válido va siempre a api.push.apple.com
    """
    with pytest.raises(ValueError):
        PushToken.crear("IOS", "evil.com/../x", None)
    ruta = respx.post(url__startswith="https://api.push.apple.com/3/device/").mock(
        return_value=httpx.Response(200)
    )
    apns = ApnsPushSender("ABCDE12345", _pem(CLAVE_EC), "TEAM123456", "com.x.app")

    await apns.envia(PushToken.crear("IOS", SECRETO_DEL_DISPOSITIVO, None), MensajePush(1))

    assert ruta.calls.last.request.url.host == "api.push.apple.com"


@respx.mock
async def test_s2_fcm_ignores_the_token_uri_of_the_account_and_checks_the_project():
    """
    S2. Given una cuenta de servicio con otro `token_uri` y un `project_id` con ruta
    When: Se crea el envío y se pide el token de acceso
    Then: El proyecto raro no vale, y el acceso se pide siempre a oauth2.googleapis.com
    """
    cuenta = json.loads(CUENTA)
    with pytest.raises(FcmConfiguracionInvalidaError):
        FcmPushSender(json.dumps({**cuenta, "project_id": "x/../../evil"}))
    oauth = respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(200, json={"access_token": "a", "expires_in": 3599})
    )
    respx.post(url__startswith="https://fcm.googleapis.com/").mock(return_value=httpx.Response(200))
    fcm = FcmPushSender(json.dumps({**cuenta, "token_uri": "https://evil.example/token"}))

    await fcm.envia(PushToken.crear("ANDROID", "fcm-token_1", None), MensajePush(1))

    assert oauth.called


@pytest.mark.parametrize("clave", ["handicap", "email", "report_reason", "player_name"])
def test_s3_personal_data_cannot_reach_a_push(clave):
    """S3. Given un dato personal / When se intenta encolar / Then no se admite."""
    assert clave not in CLAVES_PERMITIDAS
    with pytest.raises(AvisoPushInvalidoError):
        AvisoPush.alerta(UserId.generate(), PushReason.ENROLLMENT_APPROVED, {clave: "x"})


def test_s3_no_text_ever_shows_an_email_or_a_number_with_decimals():
    """
    S3. Given todos los motivos con todos los datos permitidos rellenos
    When: Se redactan
    Then: Ninguno lleva una arroba ni un número con decimales (un hándicap)
    """
    datos = dict.fromkeys(CLAVES_PERMITIDAS, "x")
    for motivo in PushReason:
        for idioma in ("es", "en"):
            cuerpo = redacta(motivo, datos, idioma, actor="Ana").cuerpo
            assert "@" not in cuerpo
            assert not any(c.isdigit() for c in cuerpo.replace("2.º", ""))


def test_s4_sentry_breadcrumbs_and_spans_hide_the_apns_device():
    """
    S4. Given una miga de pan y un span de httpx con la URL de APNs (los de la integración
        de httpx de Sentry, que viene encendida)
    When: Pasan por los ganchos de Sentry
    Then: El token del dispositivo no sale; el host y el resto, sí
    """
    from src.config.sentry_config import before_breadcrumb, before_send_transaction

    url = f"https://api.push.apple.com/3/device/{SECRETO_DEL_DISPOSITIVO}"
    miga = before_breadcrumb(
        {
            "type": "http",
            "category": "httplib",
            "message": f"POST {url}",
            "data": {"url": url, "method": "POST", "status_code": 200},
        },
        {},
    )
    transaccion = before_send_transaction(
        {"spans": [{"op": "http.client", "description": f"POST {url}", "data": {"url": url}}]},
        {},
    )

    tapada = "https://api.push.apple.com/3/device/***"
    # La miga: la URL y el mensaje tapados; lo demás, igual
    assert miga["data"] == {"url": tapada, "method": "POST", "status_code": 200}
    assert miga["message"] == f"POST {tapada}"
    assert (miga["type"], miga["category"]) == ("http", "httplib")
    assert SECRETO_DEL_DISPOSITIVO not in str(miga)
    # La transacción: el span, con su operación, y su descripción y URL tapadas
    (span,) = transaccion["spans"]
    assert span == {"op": "http.client", "description": f"POST {tapada}", "data": {"url": tapada}}
    assert SECRETO_DEL_DISPOSITIVO not in str(transaccion)


def test_s4_sentry_init_registers_the_breadcrumb_hook():
    """S4. Given Sentry con DSN / When arranca / Then lleva el gancho de las migas."""
    from unittest.mock import patch

    from src.config import sentry_config

    with (
        patch.object(sentry_config.settings, "SENTRY_DSN", "https://public@o0.ingest.sentry.io/0"),
        patch.object(sentry_config.sentry_sdk, "init") as init,
    ):
        sentry_config.init_sentry()

    assert init.call_args.kwargs["before_breadcrumb"] is sentry_config.before_breadcrumb


def test_s5_h2_and_hpack_never_log_below_warning():
    """S5. Given los loggers de h2 y hpack (cabeceras en DEBUG) / Then en WARNING."""
    import logging

    import src.modules.user.infrastructure.external.apns_push_sender  # noqa: F401

    for nombre in ("h2", "hpack"):
        assert logging.getLogger(nombre).level >= logging.WARNING


@pytest.mark.parametrize("valor", ["evil.com", "a" * 63, "g" * 64, "ab" * 101, "abcd:" + "a" * 64])
def test_s6_an_ios_token_is_hex_only(valor):
    """S6. Given un token de iOS que no es hexadecimal de 64 a 200 / Then no vale (va en la ruta)."""
    with pytest.raises(ValueError):
        PushToken.crear("IOS", valor, None)


def test_s7_traces_only_propagate_to_our_own_hosts():
    """
    S7. Given Sentry con trazas
    When: Arranca
    Then: Las cabeceras de trazas solo van a lo nuestro: nunca a Apple ni a Google
    """
    import re
    from unittest.mock import patch

    from src.config import sentry_config

    with (
        patch.object(sentry_config.settings, "SENTRY_DSN", "https://public@o0.ingest.sentry.io/0"),
        patch.object(sentry_config.sentry_sdk, "init") as init,
    ):
        sentry_config.init_sentry()

    destinos = init.call_args.kwargs["trace_propagation_targets"]
    for url in ("https://api.push.apple.com/3/device/x", "https://fcm.googleapis.com/v1/x"):
        assert not any(re.search(d, url) for d in destinos)
    assert any(re.search(d, "https://api.comebackgolf.com/health") for d in destinos)
