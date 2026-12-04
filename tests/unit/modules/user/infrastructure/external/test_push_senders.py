"""
Los adaptadores de APNs y FCM (ADR-063), sin llamar nunca a Apple ni a Google (respx).

    #   proveedor y respuesta                          | resultado
    ----|------------------------------------------|-------------------------------------
    P1  APNs alerta, 200                           | SENT; host, cabeceras y cuerpo bien
    P2  APNs número, token de sandbox              | host de sandbox, prioridad 5, solo badge
    P3  APNs 410 / 400 BadDeviceToken              | INVALID_DEVICE
    P4  APNs 500, 429, otro 400, red caída          | FAILED
    P5  APNs 403 ExpiredProviderToken              | FAILED y JWT nuevo en el siguiente
    P6  APNs: el JWT se reutiliza 50 min           | mismo JWT; a los 50 min, otro
    P7  FCM alerta, 200                            | SENT; token de acceso pedido una vez
    P8  FCM número                                 | mensaje de datos, sin notification
    P9  FCM UNREGISTERED / token inválido          | INVALID_DEVICE
    P10 FCM INVALID_ARGUMENT de otro campo, 500    | FAILED
    P11 FCM sin token de acceso                    | FAILED, sin llamar a FCM
    P12 FCM project_id que no es de Google         | no se crea
    P13 por plataforma                             | cada token a su proveedor
"""

import json
import logging
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from src.modules.user.application.ports.push_sender_port import (
    Entrega,
    MensajePush,
    ResultadoDelEnvio,
)
from src.modules.user.domain.value_objects.push_token import PushPlatform, PushToken
from src.modules.user.infrastructure.external.apns_push_sender import ApnsPushSender
from src.modules.user.infrastructure.external.fcm_push_sender import (
    FcmConfiguracionInvalidaError,
    FcmPushSender,
)
from src.modules.user.infrastructure.external.push_sender_por_plataforma import (
    PushSenderPorPlataforma,
)

pytestmark = pytest.mark.asyncio

IOS = PushToken.crear("IOS", "ab" * 32, "production")
IOS_SANDBOX = PushToken.crear("IOS", "cd" * 32, "sandbox")
ANDROID = PushToken.crear("ANDROID", "fcm-token_1:APA91" + "x" * 30, None)
ALERTA = MensajePush(3, "Te han invitado a Copa", "/player/invitations")
NUMERO = MensajePush(5)


def _pem(clave) -> str:
    return clave.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


CLAVE_EC = ec.generate_private_key(ec.SECP256R1())
CLAVE_RSA = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CUENTA = json.dumps(
    {
        "type": "service_account",
        "project_id": "comeback-golf",
        "private_key": _pem(CLAVE_RSA),
        "client_email": "push@comeback-golf.iam.gserviceaccount.com",
    }
)
FCM_URL = "https://fcm.googleapis.com/v1/projects/comeback-golf/messages:send"


class Reloj:
    def __init__(self, ahora: float = 1_800_000_000.0):
        self.ahora = ahora

    def __call__(self) -> float:
        return self.ahora


def _apns(reloj=None) -> ApnsPushSender:
    return ApnsPushSender(
        "ABCDE12345", _pem(CLAVE_EC), "TEAM123456", "com.comebackgolf.app", reloj=reloj or Reloj()
    )


class TestApns:
    @respx.mock
    async def test_envia_alert_posts_to_production_with_its_headers(self):
        """
        Given: Un token de producción y una alerta (P1)
        When: Se envía
        Then: SENT; POST a api.push.apple.com con topic, tipo alert, prioridad 10, un JWT
              ES256 con kid y team, y aps.alert, badge, sound y la ruta
        """
        ruta = respx.post(f"https://api.push.apple.com/3/device/{IOS.value}").mock(
            return_value=httpx.Response(200)
        )

        resultado = await _apns().envia(IOS, ALERTA)

        assert resultado.resultado is ResultadoDelEnvio.SENT
        peticion = ruta.calls.last.request
        assert peticion.headers["apns-topic"] == "com.comebackgolf.app"
        assert peticion.headers["apns-push-type"] == "alert"
        assert peticion.headers["apns-priority"] == "10"
        firmado = peticion.headers["authorization"].removeprefix("bearer ")
        assert jwt.get_unverified_header(firmado) == {
            "alg": "ES256",
            "kid": "ABCDE12345",
            "typ": "JWT",
        }
        claims = jwt.decode(
            firmado, CLAVE_EC.public_key(), algorithms=["ES256"], options={"verify_iat": False}
        )
        assert claims["iss"] == "TEAM123456"
        assert json.loads(peticion.content) == {
            "aps": {"alert": {"body": "Te han invitado a Copa"}, "badge": 3, "sound": "default"},
            "route": "/player/invitations",
        }

    @respx.mock
    async def test_envia_badge_to_sandbox_is_silent_and_low_priority(self):
        """
        Given: Un token de sandbox y solo el número (P2)
        When: Se envía
        Then: Al host de sandbox, prioridad 5, colapsable y solo aps.badge
        """
        ruta = respx.post(f"https://api.sandbox.push.apple.com/3/device/{IOS_SANDBOX.value}").mock(
            return_value=httpx.Response(200)
        )

        assert (await _apns().envia(IOS_SANDBOX, NUMERO)).resultado is ResultadoDelEnvio.SENT
        peticion = ruta.calls.last.request
        assert peticion.headers["apns-priority"] == "5"
        assert peticion.headers["apns-collapse-id"] == "badge"
        assert json.loads(peticion.content) == {"aps": {"badge": 5}}

    @pytest.mark.parametrize(
        ("estado", "razon"),
        [(410, "Unregistered"), (400, "BadDeviceToken"), (400, "DeviceTokenNotForTopic")],
    )
    @respx.mock
    async def test_envia_gone_or_bad_device_is_an_invalid_device(self, estado, razon):
        """
        Given: Apple responde que el dispositivo ya no vale (P3)
        When: Se envía
        Then: INVALID_DEVICE
        """
        respx.post(url__startswith="https://api.push.apple.com/").mock(
            return_value=httpx.Response(estado, json={"reason": razon})
        )

        assert (await _apns().envia(IOS, ALERTA)).resultado is ResultadoDelEnvio.INVALID_DEVICE

    @pytest.mark.parametrize(
        "respuesta",
        [
            httpx.Response(500, json={"reason": "InternalServerError"}),
            httpx.Response(429, json={"reason": "TooManyRequests"}),
            httpx.Response(400, json={"reason": "PayloadTooLarge"}),
            httpx.ConnectTimeout("lento"),
        ],
    )
    @respx.mock
    async def test_envia_other_errors_are_a_failure(self, respuesta):
        """
        Given: Otro error de Apple o la red caída (P4)
        When: Se envía
        Then: FAILED (se reintenta), sin lanzar
        """
        ruta = respx.post(url__startswith="https://api.push.apple.com/")
        if isinstance(respuesta, Exception):
            ruta.mock(side_effect=respuesta)
        else:
            ruta.mock(return_value=respuesta)

        assert (await _apns().envia(IOS, ALERTA)).resultado is ResultadoDelEnvio.FAILED

    @respx.mock
    async def test_envia_expired_provider_jwt_signs_a_new_one_next_time(self):
        """
        Given: Apple rechaza el JWT del proveedor (P5), firmado hace 5 y luego hace 21 min
        When: Se envía
        Then: Con 5 min no se firma otro (Apple no deja: TooManyProviderTokenUpdates); con
              21 min, el siguiente lleva otro recién firmado
        """
        reloj = Reloj()
        respx.post(url__startswith="https://api.push.apple.com/").mock(
            return_value=httpx.Response(403, json={"reason": "InvalidProviderToken"})
        )
        apns = _apns(reloj)
        primero = apns._firma()

        reloj.ahora += 5 * 60
        assert (await apns.envia(IOS, ALERTA)).resultado is ResultadoDelEnvio.FAILED
        assert apns._firma() == primero
        reloj.ahora += 16 * 60
        await apns.envia(IOS, ALERTA)
        assert apns._firma() != primero

    async def test_http_client_speaks_http2_without_redirects(self):
        """
        Given: El envío de APNs sin cliente dado
        When: Crea el suyo
        Then: HTTP/2 (APNs no habla otro), sin seguir redirecciones y con tope de tiempo
        """
        apns = _apns()
        cliente = apns._http()
        try:
            assert cliente._transport._pool._http2 is True
            assert cliente.follow_redirects is False
            assert cliente.timeout.read == 10.0
        finally:
            await apns.cierra()

    async def test_firma_reuses_the_jwt_for_fifty_minutes(self):
        """
        Given: El JWT del proveedor firmado ahora (P6)
        When: Se pide a los 49 minutos y a los 50
        Then: El mismo a los 49; otro a los 50
        """
        reloj = Reloj()
        apns = _apns(reloj)
        primero = apns._firma()

        reloj.ahora += 49 * 60
        assert apns._firma() == primero
        reloj.ahora += 60
        assert apns._firma() != primero


class TestFcm:
    @respx.mock
    async def test_envia_alert_gets_one_access_and_sends_a_notification(self):
        """
        Given: Una cuenta de servicio y dos alertas (P7)
        When: Se envían
        Then: SENT las dos; un solo token de acceso (JWT RS256 a oauth2 con el scope de
              FCM) y una notificación con notification_count y la ruta en data
        """
        oauth = respx.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(
                200, json={"access_token": "ya29.acceso", "expires_in": 3599}
            )
        )
        fcm = respx.post(FCM_URL).mock(return_value=httpx.Response(200, json={"name": "x"}))
        sender = FcmPushSender(CUENTA, reloj=Reloj())

        assert (await sender.envia(ANDROID, ALERTA)).resultado is ResultadoDelEnvio.SENT
        assert (await sender.envia(ANDROID, ALERTA)).resultado is ResultadoDelEnvio.SENT

        assert len(oauth.calls) == 1
        formulario = dict(
            p.split("=", 1) for p in oauth.calls.last.request.content.decode().split("&")
        )
        claims = jwt.decode(
            formulario["assertion"],
            CLAVE_RSA.public_key(),
            algorithms=["RS256"],
            options={"verify_iat": False, "verify_exp": False},
            audience="https://oauth2.googleapis.com/token",
        )
        assert claims["scope"] == "https://www.googleapis.com/auth/firebase.messaging"
        peticion = fcm.calls.last.request
        assert peticion.headers["authorization"] == "Bearer ya29.acceso"
        assert json.loads(peticion.content) == {
            "message": {
                "token": ANDROID.value,
                "notification": {"body": "Te han invitado a Copa"},
                "data": {"badge": "3", "route": "/player/invitations"},
                "android": {
                    "priority": "HIGH",
                    "ttl": "43200s",
                    "notification": {"notification_count": 3, "sound": "default"},
                },
            }
        }

    @respx.mock
    async def test_envia_badge_is_a_data_message(self):
        """
        Given: Solo el número (P8)
        When: Se envía
        Then: Un mensaje de datos, sin notification
        """
        respx.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "a", "expires_in": 3599})
        )
        fcm = respx.post(FCM_URL).mock(return_value=httpx.Response(200))

        await FcmPushSender(CUENTA, reloj=Reloj()).envia(ANDROID, NUMERO)

        mensaje = json.loads(fcm.calls.last.request.content)["message"]
        assert "notification" not in mensaje
        assert mensaje["data"] == {"badge": "5"}

    @pytest.mark.parametrize(
        "error",
        [
            {"status": "NOT_FOUND", "details": [{"errorCode": "UNREGISTERED"}]},
            {
                "status": "INVALID_ARGUMENT",
                "details": [
                    {"errorCode": "INVALID_ARGUMENT"},
                    {"fieldViolations": [{"field": "message.token", "description": "x"}]},
                ],
            },
        ],
    )
    @respx.mock
    async def test_envia_unregistered_or_invalid_token_is_an_invalid_device(self, error):
        """
        Given: FCM dice que el token no está registrado o no es válido (P9)
        When: Se envía
        Then: INVALID_DEVICE
        """
        respx.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "a", "expires_in": 3599})
        )
        respx.post(FCM_URL).mock(return_value=httpx.Response(400, json={"error": error}))

        entrega = await FcmPushSender(CUENTA, reloj=Reloj()).envia(ANDROID, ALERTA)
        assert entrega.resultado is ResultadoDelEnvio.INVALID_DEVICE

    @pytest.mark.parametrize(
        "respuesta",
        [
            httpx.Response(
                400,
                json={
                    "error": {
                        "status": "INVALID_ARGUMENT",
                        "details": [
                            {"fieldViolations": [{"field": "message.android.ttl"}]},
                        ],
                    }
                },
            ),
            # Sin decir qué campo: puede ser el mensaje; el token no se toca
            httpx.Response(
                400,
                json={
                    "error": {
                        "status": "INVALID_ARGUMENT",
                        "details": [{"errorCode": "INVALID_ARGUMENT"}],
                    }
                },
            ),
            httpx.Response(500, json={"error": {"status": "INTERNAL"}}),
            httpx.Response(401, json={"error": {"status": "UNAUTHENTICATED"}}),
        ],
    )
    @respx.mock
    async def test_envia_other_errors_are_a_failure(self, respuesta):
        """
        Given: Un INVALID_ARGUMENT de otro campo o sin campo, un 500 o un 401 (P10)
        When: Se envía
        Then: FAILED; tras un 401 se pide otro token de acceso
        """
        oauth = respx.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "a", "expires_in": 3599})
        )
        respx.post(FCM_URL).mock(return_value=respuesta)
        sender = FcmPushSender(CUENTA, reloj=Reloj())

        assert (await sender.envia(ANDROID, ALERTA)).resultado is ResultadoDelEnvio.FAILED
        await sender.envia(ANDROID, ALERTA)
        assert len(oauth.calls) == (2 if respuesta.status_code == 401 else 1)

    @respx.mock
    async def test_envia_without_access_fails_without_calling_fcm(self):
        """
        Given: Google rechaza la cuenta de servicio (P11)
        When: Se envía
        Then: FAILED y FCM ni se llama
        """
        respx.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(400, json={"error": "invalid_grant"})
        )
        fcm = respx.post(FCM_URL).mock(return_value=httpx.Response(200))

        entrega = await FcmPushSender(CUENTA, reloj=Reloj()).envia(ANDROID, ALERTA)
        assert entrega.resultado is ResultadoDelEnvio.FAILED
        assert not fcm.called

    @pytest.mark.parametrize("proyecto", ["evil.com/x", "../otro", "A", "proyecto?x=1"])
    def test_init_with_a_project_id_that_is_not_googles_is_rejected(self, proyecto):
        """
        Given: Un project_id que no es un identificador de Google (P12)
        When: Se crea el envío
        Then: No vale (va en la ruta de una URL de host fijo)
        """
        cuenta = {**json.loads(CUENTA), "project_id": proyecto}

        with pytest.raises(FcmConfiguracionInvalidaError):
            FcmPushSender(json.dumps(cuenta))


class TestPorPlataforma:
    async def test_each_token_goes_to_its_provider_and_missing_ones_are_not_accepted(self):
        """
        Given: Solo APNs configurado (P13)
        When: Se pregunta y se envía
        Then: Acepta iOS y no Android; un Android da FAILED sin proveedor
        """

        class Falso:
            def __init__(self):
                self.recibidos = []

            async def envia(self, token, mensaje):
                self.recibidos.append(token.platform)
                return Entrega(ResultadoDelEnvio.SENT)

        apns = Falso()
        sender = PushSenderPorPlataforma(apns, None)  # type: ignore[arg-type]

        assert sender.acepta(PushPlatform.IOS) and not sender.acepta(PushPlatform.ANDROID)
        assert (await sender.envia(IOS, ALERTA)).resultado is ResultadoDelEnvio.SENT
        assert (await sender.envia(ANDROID, ALERTA)).resultado is ResultadoDelEnvio.FAILED
        assert apns.recibidos == [PushPlatform.IOS]


class TestRevisionDeLosProveedores:
    @respx.mock
    async def test_apns_410_carries_since_when_the_device_is_gone(self):
        """
        Given: APNs responde 410 con su `timestamp` (milisegundos)
        When: Se envía
        Then: INVALID_DEVICE con esa fecha, en UTC y sin zona
        """
        respx.post(url__startswith="https://api.push.apple.com/").mock(
            return_value=httpx.Response(
                410, json={"reason": "Unregistered", "timestamp": 1_800_000_000_000}
            )
        )

        entrega = await _apns().envia(IOS, ALERTA)

        assert entrega.resultado is ResultadoDelEnvio.INVALID_DEVICE
        assert entrega.invalido_desde == datetime(2027, 1, 15, 8, 0)

    @respx.mock
    async def test_fcm_sender_id_mismatch_is_an_invalid_device(self):
        """Given FCM SENDER_ID_MISMATCH (token de otro proyecto) / Then INVALID_DEVICE."""
        respx.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "a", "expires_in": 3599})
        )
        respx.post(FCM_URL).mock(
            return_value=httpx.Response(
                403,
                json={
                    "error": {
                        "status": "PERMISSION_DENIED",
                        "details": [{"errorCode": "SENDER_ID_MISMATCH"}],
                    }
                },
            )
        )

        entrega = await FcmPushSender(CUENTA, reloj=Reloj()).envia(ANDROID, ALERTA)

        assert entrega.resultado is ResultadoDelEnvio.INVALID_DEVICE

    @respx.mock
    async def test_fcm_third_party_auth_error_fails_and_logs_once(self, caplog):
        """
        Given: FCM THIRD_PARTY_AUTH_ERROR (la configuración, no el dispositivo)
        When: Se envía dos veces
        Then: FAILED las dos (no se quita el token) y un solo error en el log
        """
        respx.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "a", "expires_in": 3599})
        )
        respx.post(FCM_URL).mock(
            return_value=httpx.Response(
                401,
                json={
                    "error": {
                        "status": "UNAUTHENTICATED",
                        "details": [{"errorCode": "THIRD_PARTY_AUTH_ERROR"}],
                    }
                },
            )
        )
        sender = FcmPushSender(CUENTA, reloj=Reloj())

        with caplog.at_level(logging.ERROR):
            primera = await sender.envia(ANDROID, ALERTA)
            segunda = await sender.envia(ANDROID, ALERTA)

        assert {primera.resultado, segunda.resultado} == {ResultadoDelEnvio.FAILED}
        assert caplog.text.count("THIRD_PARTY_AUTH_ERROR") == 1


class TestTerceraRevision:
    @respx.mock
    async def test_apns_alert_expires_with_it_and_the_badge_now(self):
        """
        Given: Una alerta que caduca a una hora y un número
        When: Se envían por APNs
        Then: La alerta lleva esa hora en apns-expiration; el número, 0 (solo ahora)
        """
        ruta = respx.post(url__startswith="https://api.push.apple.com/").mock(
            return_value=httpx.Response(200)
        )
        caduca = datetime(2027, 1, 15, 20, 0)
        apns = _apns()

        await apns.envia(IOS, MensajePush(1, "x", "/feed", caduca))
        await apns.envia(IOS, NUMERO)

        alerta, numero = (c.request.headers["apns-expiration"] for c in ruta.calls)
        assert alerta == str(int(caduca.replace(tzinfo=UTC).timestamp()))
        assert numero == "0"

    @respx.mock
    async def test_fcm_alert_lives_until_it_expires_and_the_badge_not_at_all(self):
        """
        Given: Una alerta que caduca en 2 h y un número
        When: Se envían por FCM
        Then: ttl de 7200 s la alerta; 0 s el número
        """
        respx.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "a", "expires_in": 3599})
        )
        fcm = respx.post(FCM_URL).mock(return_value=httpx.Response(200))
        reloj = Reloj()
        ahora = datetime.fromtimestamp(reloj.ahora, tz=UTC).replace(tzinfo=None)
        sender = FcmPushSender(CUENTA, reloj=reloj)

        await sender.envia(ANDROID, MensajePush(1, "x", "/feed", ahora + timedelta(hours=2)))
        await sender.envia(ANDROID, NUMERO)

        alerta, numero = (json.loads(c.request.content)["message"]["android"] for c in fcm.calls)
        assert (alerta["ttl"], numero["ttl"]) == ("7200s", "0s")

    @pytest.mark.parametrize("estado", [400, 410])
    @respx.mock
    async def test_apns_gone_without_timestamp_is_gone_since_the_send(self, estado):
        """
        Given: APNs dice que el dispositivo no vale, sin `timestamp`
        When: Se envía
        Then: INVALID_DEVICE desde que se mandó (un token guardado después vale)
        """
        respx.post(url__startswith="https://api.push.apple.com/").mock(
            return_value=httpx.Response(estado, json={"reason": "BadDeviceToken"})
        )
        reloj = Reloj()

        entrega = await _apns(reloj).envia(IOS, ALERTA)

        assert entrega.resultado is ResultadoDelEnvio.INVALID_DEVICE
        assert entrega.invalido_desde == datetime.fromtimestamp(reloj.ahora, tz=UTC).replace(
            tzinfo=None
        )

    @respx.mock
    async def test_fcm_unregistered_is_gone_since_the_send(self):
        """Given FCM UNREGISTERED / When se envía / Then INVALID_DEVICE desde que se mandó."""
        respx.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "a", "expires_in": 3599})
        )
        respx.post(FCM_URL).mock(
            return_value=httpx.Response(
                404, json={"error": {"details": [{"errorCode": "UNREGISTERED"}]}}
            )
        )
        reloj = Reloj()

        entrega = await FcmPushSender(CUENTA, reloj=reloj).envia(ANDROID, ALERTA)

        assert entrega.invalido_desde == datetime.fromtimestamp(reloj.ahora, tz=UTC).replace(
            tzinfo=None
        )

    async def test_clients_ignore_the_environment(self):
        """Given los dos adaptadores / Then sus clientes no leen proxies ni certificados del entorno."""
        apns, fcm = _apns(), FcmPushSender(CUENTA)
        try:
            assert apns._http()._trust_env is False
            assert fcm._http()._trust_env is False
        finally:
            await apns.cierra()
            await fcm.cierra()


class TestCuerposRaros:
    @pytest.mark.parametrize(
        ("estado", "resultado"),
        [(400, ResultadoDelEnvio.FAILED), (410, ResultadoDelEnvio.INVALID_DEVICE)],
    )
    @respx.mock
    async def test_apns_body_that_is_not_an_object_has_no_reason(self, estado, resultado):
        """
        Given: APNs responde con un JSON que no es un objeto (una lista)
        When: Se envía
        Then: Sin razón ni excepción: un 400, fallo; un 410, inválido desde el envío
        """
        respx.post(url__startswith="https://api.push.apple.com/").mock(
            return_value=httpx.Response(estado, json=["raro"])
        )
        reloj = Reloj()

        entrega = await _apns(reloj).envia(IOS, ALERTA)

        assert entrega.resultado is resultado
        if resultado is ResultadoDelEnvio.INVALID_DEVICE:
            assert entrega.invalido_desde == datetime.fromtimestamp(reloj.ahora, tz=UTC).replace(
                tzinfo=None
            )
