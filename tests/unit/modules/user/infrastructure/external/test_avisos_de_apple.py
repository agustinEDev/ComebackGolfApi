"""
El lector de los avisos de servidor a servidor de Apple (ADR-062), contra un JWKS simulado
(el cliente de PyJWT de verdad, sin red).

| Caso | Aviso                                         | Resultado                       |
|------|-----------------------------------------------|---------------------------------|
| A1   | bueno, aud = bundle id, events en texto       | tipo, sub y cuándo              |
| A2   | aud = Services ID                             | vale                            |
| A3   | events ya como objeto                         | vale                            |
| A4   | tipo desconocido                              | tipo None                       |
| A5   | event_time en milisegundos                    | se pasa a segundos              |
| A6   | sin event_time, o no numérico                 | cuándo None                     |
| B1   | firmado con otra clave                        | AvisoDeAppleInvalidoError       |
| B2   | HS256 / alg none                              | inválido                        |
| B3   | otro emisor / otra audiencia                  | inválido                        |
| B4   | caducado / iat futuro / sin iat               | inválido                        |
| B5   | sin events / events no JSON / sin sub / tipo  | inválido                        |
| B6   | un texto que no es un JWT                     | inválido                        |
| L1   | el log no lleva el aviso, el sub ni el correo |                                 |
"""

import io
import json
import logging
import time
import types
from datetime import UTC, datetime

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from src.modules.user.application.ports.notificaciones_de_apple_port import (
    AvisoDeAppleInvalidoError,
    AvisoDeAppleNoComprobableError,
    TipoDeAvisoDeApple,
)
from src.modules.user.infrastructure.external.apple_sign_in_service import (
    APPLE_ISSUER,
    ESPERA_ENTRE_RECARGAS,
    cliente_de_las_claves,
)
from src.modules.user.infrastructure.external.avisos_de_apple import LectorDeAvisosDeApple

pytestmark = pytest.mark.asyncio

BUNDLE_ID = "com.comebackgolf.app"
SERVICES_ID = "com.comebackgolf.signin"
SUB = "001234.5678abcdef.0910"
CORREO = "abc123@privaterelay.appleid.com"
CLAVE_DE_APPLE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTRA_CLAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CUANDO = 1_764_700_000


def _jwk(clave, kid):
    datos = jwt.algorithms.RSAAlgorithm.to_jwk(clave.public_key(), as_dict=True)
    return {**datos, "kid": kid, "alg": "RS256", "use": "sig"}


class _JWKS:
    """El /auth/keys de Apple, simulado: cuenta cuántas veces se pide; y el reloj de PyJWT."""

    def __init__(self, monkeypatch):
        self.pedidas = 0
        self.monotonic = 1000.0
        jwks = self

        class _Abridor:
            def open(self, peticion, timeout):
                jwks.pedidas += 1
                return io.BytesIO(json.dumps({"keys": [_jwk(CLAVE_DE_APPLE, "apple-1")]}).encode())

        monkeypatch.setattr(jwt.jwks_client.urllib.request, "build_opener", lambda *h: _Abridor())
        monkeypatch.setattr(
            jwt.jwks_client, "time", types.SimpleNamespace(monotonic=lambda: jwks.monotonic)
        )


@pytest.fixture(autouse=True)
def jwks(monkeypatch):
    return _JWKS(monkeypatch)


@pytest.fixture
def lector():
    return LectorDeAvisosDeApple((BUNDLE_ID, SERVICES_ID), claves=cliente_de_las_claves())


def _events(**cambios):
    events = {
        "type": "consent-revoked",
        "sub": SUB,
        "email": CORREO,
        "is_private_email": "true",
        "event_time": CUANDO,
    }
    for nombre, valor in cambios.items():
        if valor is None:
            events.pop(nombre, None)
        else:
            events[nombre] = valor
    return events


def _aviso(*, clave=CLAVE_DE_APPLE, algoritmo="RS256", ev=None, **cambios) -> str:
    """Un aviso firmado; `ev`, los events (en texto); `cambios`, las claims tal cual."""
    ahora = int(time.time())
    claims = {
        "iss": APPLE_ISSUER,
        "aud": BUNDLE_ID,
        "iat": ahora,
        "jti": "j-1",
        "events": json.dumps(ev if ev is not None else _events()),
    }
    for nombre, valor in cambios.items():
        if valor is None:
            claims.pop(nombre, None)
        else:
            claims[nombre] = valor
    return jwt.encode(claims, clave, algorithm=algoritmo, headers={"kid": "apple-1"})


async def test_a1_a_good_notification_gives_type_subject_and_time(lector):
    """Given un aviso bueno al bundle id / When se lee / Then tipo, sub y cuándo (UTC)."""
    aviso = await lector.lee(_aviso())

    assert aviso.tipo == TipoDeAvisoDeApple.PERMISO_RETIRADO
    assert aviso.subject == SUB
    assert aviso.ocurrio == datetime.fromtimestamp(CUANDO, UTC).replace(tzinfo=None)


async def test_a2_the_services_id_is_accepted_as_audience(lector):
    """Given un aviso con aud = Services ID / When se lee / Then vale."""
    assert (await lector.lee(_aviso(aud=SERVICES_ID))).subject == SUB


async def test_a3_events_as_an_object_is_accepted(lector):
    """Given `events` ya como objeto / When se lee / Then vale."""
    assert (await lector.lee(_aviso(**{"events": _events()}))).subject == SUB


@pytest.mark.parametrize("tipo", ["email-disabled", "email-enabled", "account-delete"])
async def test_a1b_each_known_type_is_read(lector, tipo):
    """Given cada tipo conocido / When se lee / Then su tipo."""
    assert (await lector.lee(_aviso(ev=_events(type=tipo)))).tipo == TipoDeAvisoDeApple(tipo)


@pytest.mark.parametrize("escrito", ["account-delete", "account-deleted"])
async def test_a1c_both_spellings_of_account_delete_are_the_same_event(lector, escrito):
    """
    Given: El evento de Apple ID borrado, escrito de las dos maneras que usa Apple
    When: Se lee
    Then: Los dos son CUENTA_BORRADA
    """
    aviso = await lector.lee(_aviso(ev=_events(type=escrito)))

    assert aviso.tipo == TipoDeAvisoDeApple.CUENTA_BORRADA


@pytest.mark.parametrize("tipo", ["account-deletes", "Account-Delete", "consent-revoke"])
async def test_a4b_near_misses_are_still_unknown(lector, tipo):
    """Given un tipo parecido pero no igual / When se lee / Then desconocido (None)."""
    assert (await lector.lee(_aviso(ev=_events(type=tipo)))).tipo is None


async def test_a4_an_unknown_type_is_read_as_none(lector):
    """Given un tipo que Apple añada mañana / When se lee / Then tipo None (se ignora)."""
    assert (await lector.lee(_aviso(ev=_events(type="new-thing")))).tipo is None


async def test_a5_event_time_in_milliseconds_is_converted(lector):
    """Given event_time en milisegundos / When se lee / Then el mismo instante."""
    aviso = await lector.lee(_aviso(ev=_events(event_time=CUANDO * 1000)))

    assert aviso.ocurrio == datetime.fromtimestamp(CUANDO, UTC).replace(tzinfo=None)


@pytest.mark.parametrize("valor", [None, "1764700000", True, -5, 0])
async def test_a6_a_missing_or_odd_event_time_falls_back_to_iat(lector, valor):
    """
    Given: event_time ausente o raro
    When: Se lee
    Then: Cuenta el `iat` del aviso: siempre hay una hora con la que decidir qué es tarde
    """
    emitido = int(time.time()) - 5

    aviso = await lector.lee(_aviso(ev=_events(event_time=valor), iat=emitido))

    assert aviso.ocurrio == datetime.fromtimestamp(emitido, UTC).replace(tzinfo=None)


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(lambda: _aviso(clave=OTRA_CLAVE), id="B1-otra-clave"),
        pytest.param(lambda: _aviso(iss="https://evil.example"), id="B3-emisor"),
        pytest.param(lambda: _aviso(aud="com.otra.app"), id="B3-audiencia"),
        pytest.param(lambda: _aviso(aud=None), id="B3-sin-audiencia"),
        pytest.param(lambda: _aviso(exp=int(time.time()) - 120), id="B4-caducado"),
        pytest.param(lambda: _aviso(iat=int(time.time()) + 600), id="B4-iat-futuro"),
        pytest.param(lambda: _aviso(iat=None), id="B4-sin-iat"),
        pytest.param(lambda: _aviso(**{"events": None}), id="B5-sin-events"),
        pytest.param(lambda: _aviso(**{"events": "{no json"}), id="B5-no-json"),
        pytest.param(lambda: _aviso(**{"events": "[1]"}), id="B5-no-objeto"),
        pytest.param(lambda: _aviso(ev=_events(sub=None)), id="B5-sin-sub"),
        pytest.param(lambda: _aviso(ev=_events(sub="  ")), id="B5-sub-vacio"),
        pytest.param(lambda: _aviso(ev=_events(sub="x" * 256)), id="B5-sub-largo"),
        pytest.param(lambda: _aviso(ev=_events(type=None)), id="B5-sin-tipo"),
        pytest.param(
            lambda: _aviso(**{"events": json.dumps(_events()) + " " * 5000}),
            id="B5-events-largo",
        ),
        pytest.param(lambda: "no-es-un-jwt", id="B6-texto"),
    ],
)
async def test_b_an_invalid_notification_is_rejected(lector, payload):
    """Given un aviso que no es de Apple o no vale / When se lee / Then inválido."""
    with pytest.raises(AvisoDeAppleInvalidoError):
        await lector.lee(payload())


async def test_b2_symmetric_or_unsigned_algorithms_are_rejected(lector):
    """Given un aviso HS256 o sin firma (alg none) / When se lee / Then inválido."""
    claims = {"iss": APPLE_ISSUER, "aud": BUNDLE_ID, "iat": int(time.time()), "events": "{}"}
    hs256 = jwt.encode(claims, "x" * 32, algorithm="HS256", headers={"kid": "apple-1"})
    sin_firma = jwt.encode(claims, None, algorithm="none", headers={"kid": "apple-1"})

    for payload in (hs256, sin_firma):
        with pytest.raises(AvisoDeAppleInvalidoError):
            await lector.lee(payload)


async def test_l1_the_log_never_carries_the_payload_subject_or_email(lector, caplog):
    """Given avisos buenos y malos / When se leen / Then ni el aviso, ni el sub ni el correo."""
    caplog.set_level(logging.DEBUG)
    bueno, malo = _aviso(), _aviso(aud="com.otra.app")

    await lector.lee(bueno)
    with pytest.raises(AvisoDeAppleInvalidoError):
        await lector.lee(malo)
    with pytest.raises(AvisoDeAppleInvalidoError):
        await lector.lee(_aviso(ev=_events(type=None)))

    for secreto in (bueno, malo, SUB, CORREO):
        assert secreto not in caplog.text


async def test_the_reader_needs_a_client_id():
    """Given sin client id / When se crea el lector / Then ValueError."""
    with pytest.raises(ValueError):
        LectorDeAvisosDeApple(("",), claves=cliente_de_las_claves())
    with pytest.raises(ValueError):
        LectorDeAvisosDeApple((), claves=cliente_de_las_claves())


async def test_m3_unknown_kids_refetch_the_keys_at_most_once_every_5_minutes(jwks):
    """
    Given: Las claves ya en caché, y avisos firmados con un `kid` que no está
    When: Llegan dos seguidos, otro antes de 5 minutos y otro pasados
    Then: Todos, no comprobables AHORA (503: si es de Apple, lo reenvía); las claves se
          piden una vez para la caché, una para el primero y ninguna hasta pasados 5
          minutos, entonces una más
    """
    lector = LectorDeAvisosDeApple((BUNDLE_ID,), claves=cliente_de_las_claves())
    await lector.lee(_aviso())
    assert jwks.pedidas == 1
    inventado = jwt.encode(
        {"iss": APPLE_ISSUER, "aud": BUNDLE_ID, "iat": int(time.time()), "events": "{}"},
        OTRA_CLAVE,
        algorithm="RS256",
        headers={"kid": "inventado"},
    )
    jwks.monotonic += ESPERA_ENTRE_RECARGAS + 1

    for _ in range(2):
        with pytest.raises(AvisoDeAppleNoComprobableError):
            await lector.lee(inventado)
    assert jwks.pedidas == 2

    jwks.monotonic += ESPERA_ENTRE_RECARGAS - 1
    with pytest.raises(AvisoDeAppleNoComprobableError):
        await lector.lee(inventado)
    assert jwks.pedidas == 2

    jwks.monotonic += 2
    with pytest.raises(AvisoDeAppleNoComprobableError):
        await lector.lee(inventado)
    assert jwks.pedidas == 3
    assert ESPERA_ENTRE_RECARGAS == 300


@pytest.mark.parametrize("fallo", ["red", "tiempo", "respuesta_rota", "no_json", "cortada"])
async def test_t1_keys_that_cannot_be_fetched_now_are_temporary(monkeypatch, fallo):
    """
    Given: Las claves de Apple sin pedir aún, y Apple que no responde, tarda, responde algo
           que no es un juego de claves, algo que no es JSON o una respuesta cortada
    When: Llega un aviso
    Then: AvisoDeAppleNoComprobableError (503): pasajero, Apple lo reenvía
    """
    import urllib.error

    class _Abridor:
        def open(self, peticion, timeout):
            if fallo == "red":
                raise urllib.error.URLError("caída")
            if fallo == "tiempo":
                raise TimeoutError()
            if fallo == "no_json":
                return io.BytesIO(b"<html>Bad gateway</html>")
            if fallo == "cortada":
                return io.BytesIO(b'{"keys": [{"kty": "RSA", "kid": "app')
            return io.BytesIO(b"[]")

    monkeypatch.setattr(jwt.jwks_client.urllib.request, "build_opener", lambda *h: _Abridor())
    lector = LectorDeAvisosDeApple((BUNDLE_ID,), claves=cliente_de_las_claves())

    with pytest.raises(AvisoDeAppleNoComprobableError):
        await lector.lee(_aviso())


async def test_t2_a_token_without_key_id_is_invalid_not_temporary(lector):
    """Given un aviso sin `kid` en la cabecera / When se lee / Then inválido (400)."""
    sin_kid = jwt.encode(
        {"iss": APPLE_ISSUER, "aud": BUNDLE_ID, "iat": int(time.time()), "events": "{}"},
        CLAVE_DE_APPLE,
        algorithm="RS256",
    )

    with pytest.raises(AvisoDeAppleInvalidoError):
        await lector.lee(sin_kid)


async def test_l2_an_unknown_kid_has_its_own_log_line_without_token_data(jwks, caplog):
    """
    Given: Las claves en caché y un aviso con un `kid` que no está, dentro de la espera
    When: Se lee
    Then: 503 y su propia línea en el log, sin el `kid`, el aviso ni nada suyo
    """
    caplog.set_level(logging.DEBUG)
    lector = LectorDeAvisosDeApple((BUNDLE_ID,), claves=cliente_de_las_claves())
    await lector.lee(_aviso())
    inventado = jwt.encode(
        {"iss": APPLE_ISSUER, "aud": BUNDLE_ID, "iat": int(time.time()), "events": "{}"},
        OTRA_CLAVE,
        algorithm="RS256",
        headers={"kid": "kid-inventado-123"},
    )

    with pytest.raises(AvisoDeAppleNoComprobableError):
        await lector.lee(inventado)

    assert "Apple notification with an unknown key id" in caplog.text
    assert "kid-inventado-123" not in caplog.text and inventado not in caplog.text
