"""
«Iniciar sesión con Apple» contra un Apple simulado (ADR-060): ni una llamada de verdad.
Las peticiones a /auth/token y /auth/revoke van a un httpx.MockTransport y las claves
públicas (/auth/keys) a un urllib simulado, con la caché y la recarga de PyJWT de verdad.

  S  el client secret: ES256, kid, iss, aud, sub, una hora como mucho, reutilizado
  K  el canje: lo que se manda (web, app de Android, iOS) y lo que se devuelve
  V  el id_token: bueno, emisor, audiencia, caducado, firma, algoritmo, nonce, kid
     desconocido (se recarga una vez), email_verified/is_private_email
  R  la revocación
  L  el log no lleva códigos, tokens, correos ni el sub
"""

import base64
import hashlib
import hmac
import io
import json
import logging
import time
import types
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from src.modules.user.application.ports.apple_sign_in_service_interface import (
    AppleRevocacionImposibleError,
    AppleSignInError,
    ClienteDeApple,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.external import apple_sign_in_service as modulo
from src.modules.user.infrastructure.external.apple_sign_in_service import (
    APPLE_ISSUER,
    APPLE_KEYS_URL,
    APPLE_REVOKE_URL,
    APPLE_TOKEN_URL,
    EDAD_MAXIMA_DEL_IDENTITY_TOKEN,
    ESPERA_ENTRE_RECARGAS,
    VIGENCIA_DE_LAS_CLAVES,
    AppleSignInService,
    ConfiguracionDeApple,
    cliente_de_las_claves,
)

pytestmark = pytest.mark.asyncio

SERVICES_ID = "com.comebackgolf.signin"
BUNDLE_ID = "com.comebackgolf.app"
TEAM_ID = "K3ZB78KK3A"
KEY_ID = "QC6WS3TGJV"
VUELTA = "https://api.comebackgolf.com/api/v1/auth/apple/callback"
VUELTA_VIEJA = "https://api.otro-sitio.example/api/v1/auth/apple/callback"
RAW_NONCE = "nonce-en-claro-del-front-0123456789"
SUB = "001234.5678abcdef.0910"
CORREO = "abc123@privaterelay.appleid.com"
CODIGO = "c0de-de-apple-secreto"
REFRESH = "r.refresh-token-secreto"

CLAVE_P8 = ec.generate_private_key(ec.SECP256R1())
PEM_P8 = CLAVE_P8.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()
CLAVE_DE_APPLE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTRA_CLAVE_RSA = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk(clave: rsa.RSAPrivateKey, kid: str) -> dict:
    datos = jwt.algorithms.RSAAlgorithm.to_jwk(clave.public_key(), as_dict=True)
    return {**datos, "kid": kid, "alg": "RS256", "use": "sig"}


def _id_token(
    *,
    clave=CLAVE_DE_APPLE,
    kid: str = "apple-1",
    algoritmo: str = "RS256",
    **cambios,
) -> str:
    ahora = int(time.time())
    claims = {
        "iss": APPLE_ISSUER,
        "aud": SERVICES_ID,
        "exp": ahora + 600,
        "iat": ahora,
        "sub": SUB,
        "nonce": hashlib.sha256(RAW_NONCE.encode()).hexdigest(),
        "email": CORREO,
        "email_verified": "true",
        "is_private_email": "true",
    }
    for nombre, valor in cambios.items():
        if valor is None:
            claims.pop(nombre, None)
        else:
            claims[nombre] = valor
    return jwt.encode(claims, clave, algorithm=algoritmo, headers={"kid": kid})


class _Apple:
    """El Apple simulado: /auth/token, /auth/revoke y /auth/keys."""

    def __init__(self, monkeypatch):
        self.peticiones: list[httpx.Request] = []
        self.respuesta_del_token: httpx.Response | Exception = httpx.Response(
            200, json={"id_token": _id_token(), "refresh_token": REFRESH, "access_token": "a"}
        )
        self.respuesta_del_revoke: httpx.Response | Exception = httpx.Response(200)
        self.juego_de_claves = {"keys": [_jwk(CLAVE_DE_APPLE, "apple-1")]}
        self.claves_pedidas: list[str] = []
        self.monotonic = 1000.0
        apple = self

        class _Abridor:
            def open(self, peticion, timeout):
                apple.claves_pedidas.append(peticion.full_url)
                return io.BytesIO(json.dumps(apple.juego_de_claves).encode())

        monkeypatch.setattr(jwt.jwks_client.urllib.request, "build_opener", lambda *h: _Abridor())
        # Solo el reloj del cliente de claves (la espera entre recargas), no el de asyncio
        monkeypatch.setattr(
            jwt.jwks_client, "time", types.SimpleNamespace(monotonic=lambda: apple.monotonic)
        )

    def manejador(self, peticion: httpx.Request) -> httpx.Response:
        self.peticiones.append(peticion)
        respuesta = (
            self.respuesta_del_token
            if str(peticion.url) == APPLE_TOKEN_URL
            else self.respuesta_del_revoke
        )
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta

    def formulario(self, indice: int = -1) -> dict[str, str]:
        return {k: v[0] for k, v in parse_qs(self.peticiones[indice].content.decode()).items()}


@pytest.fixture
def apple(monkeypatch):
    return _Apple(monkeypatch)


@pytest.fixture
def reloj():
    # La hora de ahora (los id_token de prueba van con la de verdad), que los tests mueven
    return types.SimpleNamespace(ahora=float(int(time.time())))


@pytest.fixture
def servicio(apple, reloj):
    configuracion = ConfiguracionDeApple(
        team_id=TEAM_ID,
        key_id=KEY_ID,
        private_key=PEM_P8,
        services_id=SERVICES_ID,
        bundle_id=BUNDLE_ID,
        redirect_uris=(VUELTA, VUELTA_VIEJA),
    )
    return AppleSignInService(
        configuracion,
        claves=cliente_de_las_claves(),
        transporte=httpx.MockTransport(apple.manejador),
        reloj=lambda: reloj.ahora,
    )


# --- S: el client secret ---


async def test_s_client_secret_with_web_client_is_es256_with_apple_claims(servicio, reloj):
    """
    Given: El servicio con la .p8
    When: Se pide el client secret de la web
    Then: ES256 con kid = Key ID; iss = Team ID, aud = Apple, sub = Services ID, una hora;
          verificable con la clave pública de la .p8
    """
    secreto = servicio.client_secret(SERVICES_ID)

    cabecera = jwt.get_unverified_header(secreto)
    assert cabecera["alg"] == "ES256"
    assert cabecera["kid"] == KEY_ID
    claims = jwt.decode(
        secreto,
        CLAVE_P8.public_key(),
        algorithms=["ES256"],
        audience=APPLE_ISSUER,
        options={"verify_exp": False, "verify_iat": False},
    )
    assert claims["iss"] == TEAM_ID
    assert claims["sub"] == SERVICES_ID
    assert claims["iat"] == int(reloj.ahora)
    assert 0 < claims["exp"] - claims["iat"] <= 3600


async def test_s_client_secret_with_time_passing_is_reused_then_renewed(servicio, reloj):
    """
    Given: Un client secret ya hecho
    When: Se pide otra vez a los 54 minutos y luego a los 56
    Then: El mismo mientras le queden más de 5 minutos; luego uno nuevo
    """
    primero = servicio.client_secret(SERVICES_ID)

    reloj.ahora += 54 * 60
    assert servicio.client_secret(SERVICES_ID) == primero
    reloj.ahora += 2 * 60
    assert servicio.client_secret(SERVICES_ID) != primero


async def test_s_client_secret_per_client_has_its_own_sub(servicio):
    """
    Given: Los dos client ids
    When: Se pide el secret de cada uno
    Then: Cada uno con su sub
    """
    for client_id in (SERVICES_ID, BUNDLE_ID):
        claims = jwt.decode(
            servicio.client_secret(client_id),
            CLAVE_P8.public_key(),
            algorithms=["ES256"],
            audience=APPLE_ISSUER,
            options={"verify_exp": False, "verify_iat": False},
        )
        assert claims["sub"] == client_id


async def test_s_constructor_with_rsa_key_refuses():
    """
    Given: Una clave privada que no es EC P-256
    When: Se crea el servicio
    Then: ValueError: Apple solo firma con ES256
    """
    pem = OTRA_CLAVE_RSA.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    configuracion = ConfiguracionDeApple(TEAM_ID, KEY_ID, pem, SERVICES_ID, BUNDLE_ID, (VUELTA,))

    with pytest.raises(ValueError):
        AppleSignInService(configuracion)


# --- K: el canje ---


async def test_k_canjea_with_web_client_posts_code_secret_and_redirect(servicio, apple):
    """
    Given: Un código de la web
    When: Se canjea
    Then: POST a /auth/token con el Services ID, su secret, el código y la vuelta web
    """
    await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)

    assert str(apple.peticiones[0].url) == APPLE_TOKEN_URL
    formulario = apple.formulario()
    assert formulario["client_id"] == SERVICES_ID
    assert formulario["code"] == CODIGO
    assert formulario["grant_type"] == "authorization_code"
    assert formulario["redirect_uri"] == VUELTA
    assert jwt.get_unverified_header(formulario["client_secret"])["kid"] == KEY_ID


async def test_k_canjea_from_android_app_uses_app_callback(servicio, apple):
    """
    Given: Un código pedido desde la app de Android
    When: Se canjea con from_app
    Then: La vuelta es la de la app, en el mismo host
    """
    await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE, from_app=True)

    assert (
        apple.formulario()["redirect_uri"]
        == "https://api.comebackgolf.com/api/v1/auth/apple/app-callback"
    )


async def test_k_canjea_with_native_client_uses_bundle_id_without_redirect(servicio, apple):
    """
    Given: Un código de la hoja nativa de iOS (id_token con aud = bundle id)
    When: Se canjea
    Then: Con el bundle id, sin redirect_uri, y la identidad lleva ese client id
    """
    apple.respuesta_del_token = httpx.Response(
        200, json={"id_token": _id_token(aud=BUNDLE_ID), "refresh_token": REFRESH}
    )

    identidad = await servicio.canjea(CODIGO, cliente=ClienteDeApple.NATIVO, raw_nonce=RAW_NONCE)

    formulario = apple.formulario()
    assert formulario["client_id"] == BUNDLE_ID
    assert "redirect_uri" not in formulario
    assert identidad.client_id == BUNDLE_ID


async def test_k_canjea_with_native_client_and_from_app_refuses(servicio, apple):
    """
    Given: from_app con la app de iOS (no tiene sentido: no vuelve por la API)
    When: Se canjea
    Then: AppleSignInError, sin llamar a Apple
    """
    with pytest.raises(AppleSignInError):
        await servicio.canjea(
            CODIGO, cliente=ClienteDeApple.NATIVO, raw_nonce=RAW_NONCE, from_app=True
        )
    assert apple.peticiones == []


async def test_k_canjea_with_good_answer_returns_apple_identity(servicio):
    """
    Given: Apple responde bien
    When: Se canjea
    Then: Identidad de Apple con sub, correo, verificado, de reenvío, refresh token y
          client id; sin nombre
    """
    identidad = await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)

    assert identidad.provider == OAuthProvider.APPLE
    assert identidad.subject == SUB
    assert identidad.email == CORREO
    assert identidad.email_verified is True
    assert identidad.is_private_email is True
    assert identidad.refresh_token == REFRESH
    assert identidad.client_id == SERVICES_ID
    assert (identidad.first_name, identidad.last_name) == ("", "")


@pytest.mark.parametrize("estado", [400, 401, 500, 503])
async def test_k_canjea_with_apple_error_status_raises(servicio, apple, estado):
    """
    Given: Apple responde con error (invalid_grant, caída...)
    When: Se canjea
    Then: AppleSignInError
    """
    apple.respuesta_del_token = httpx.Response(estado, json={"error": "invalid_grant"})

    with pytest.raises(AppleSignInError):
        await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)


async def test_k_canjea_with_network_error_raises(servicio, apple):
    """
    Given: Apple no responde
    When: Se canjea
    Then: AppleSignInError
    """
    apple.respuesta_del_token = httpx.ConnectTimeout("sin red")

    with pytest.raises(AppleSignInError):
        await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"refresh_token": REFRESH},
        {"id_token": "x"},
        # Un id_token bueno sin refresh token: sin él no se podría revocar nunca
        {"id_token": _id_token()},
        {"id_token": _id_token(), "refresh_token": ""},
        {"id_token": 7, "refresh_token": REFRESH},
        ["no", "objeto"],
    ],
)
async def test_k_canjea_with_missing_tokens_raises(servicio, apple, cuerpo):
    """
    Given: Una respuesta 200 sin id_token o sin refresh token
    When: Se canjea
    Then: AppleSignInError (sin refresh token no se podría revocar)
    """
    apple.respuesta_del_token = httpx.Response(200, json=cuerpo)

    with pytest.raises(AppleSignInError):
        await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)


async def test_k_canjea_with_unreadable_body_raises(servicio, apple):
    """
    Given: Un 200 que no es JSON
    When: Se canjea
    Then: AppleSignInError
    """
    apple.respuesta_del_token = httpx.Response(200, content=b"<html>")

    with pytest.raises(AppleSignInError):
        await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)


@pytest.mark.parametrize(("codigo", "nonce"), [("", RAW_NONCE), (CODIGO, "")])
async def test_k_canjea_without_code_or_nonce_refuses_without_calling(
    servicio, apple, codigo, nonce
):
    """
    Given: Sin código o sin nonce
    When: Se canjea
    Then: AppleSignInError, sin llamar a Apple
    """
    with pytest.raises(AppleSignInError):
        await servicio.canjea(codigo, cliente=ClienteDeApple.WEB, raw_nonce=nonce)
    assert apple.peticiones == []


# --- V: el id_token ---


def _con_id_token(apple: _Apple, id_token: str) -> None:
    apple.respuesta_del_token = httpx.Response(
        200, json={"id_token": id_token, "refresh_token": REFRESH}
    )


@pytest.mark.parametrize(
    "malo",
    [
        {"iss": "https://appleid.apple.com.evil"},
        {"iss": "https://accounts.google.com"},
        {"aud": "com.otra.app"},
        {"aud": BUNDLE_ID},  # el de iOS no vale para la web
        {"exp": int(time.time()) - 61},
        {"iat": int(time.time()) + 600},
        {"exp": None},
        {"iat": None},
        {"sub": None},
        {"sub": ""},
        {"iss": None},
        {"nonce": None},
        {"nonce": hashlib.sha256(b"otro").hexdigest()},
        {"nonce": RAW_NONCE},  # el nonce en claro no vale: tiene que ser su SHA-256
    ],
)
async def test_v_canjea_with_bad_claim_raises(servicio, apple, malo):
    """
    Given: Un id_token bien firmado con una claim mala (emisor, audiencia, caducidad,
           iat del futuro, sub o nonce)
    When: Se canjea
    Then: AppleSignInError
    """
    _con_id_token(apple, _id_token(**malo))

    with pytest.raises(AppleSignInError):
        await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)


async def test_v_canjea_with_expiry_inside_leeway_accepts(servicio, apple):
    """
    Given: Un id_token caducado hace 30 s (dentro del margen de 60 s)
    When: Se canjea
    Then: Vale
    """
    _con_id_token(apple, _id_token(exp=int(time.time()) - 30))

    identidad = await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)

    assert identidad.subject == SUB


async def test_v_canjea_with_bad_signature_raises(servicio, apple):
    """
    Given: Un id_token firmado con otra clave pero con el kid de Apple
    When: Se canjea
    Then: AppleSignInError
    """
    _con_id_token(apple, _id_token(clave=OTRA_CLAVE_RSA))

    with pytest.raises(AppleSignInError):
        await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)


def _jwt_a_mano(algoritmo: str, secreto: bytes | None) -> str:
    """Un JWT firmado a mano (PyJWT no deja firmar HS256 con una clave pública)."""

    def b64(datos: bytes) -> str:
        return base64.urlsafe_b64encode(datos).rstrip(b"=").decode()

    ahora = int(time.time())
    cabecera = b64(json.dumps({"alg": algoritmo, "kid": "apple-1", "typ": "JWT"}).encode())
    cuerpo = b64(
        json.dumps(
            {
                "iss": APPLE_ISSUER,
                "aud": SERVICES_ID,
                "exp": ahora + 600,
                "iat": ahora,
                "sub": SUB,
                "nonce": hashlib.sha256(RAW_NONCE.encode()).hexdigest(),
                "email": CORREO,
                "email_verified": True,
            }
        ).encode()
    )
    firmado = f"{cabecera}.{cuerpo}".encode()
    firma = b64(hmac.new(secreto, firmado, hashlib.sha256).digest()) if secreto else ""
    return f"{cabecera}.{cuerpo}.{firma}"


@pytest.mark.parametrize(
    "token",
    [
        lambda: _id_token(algoritmo="RS512"),
        # La confusión de algoritmos: HS256 con la clave pública de Apple como secreto
        lambda: _jwt_a_mano(
            "HS256",
            CLAVE_DE_APPLE.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
            ),
        ),
        lambda: _jwt_a_mano("none", None),
    ],
)
async def test_v_canjea_with_other_algorithm_raises(servicio, apple, token):
    """
    Given: Un id_token RS512, HS256 con la clave pública como secreto o sin firma
    When: Se canjea
    Then: AppleSignInError: solo RS256
    """
    _con_id_token(apple, token())

    with pytest.raises(AppleSignInError):
        await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)


async def test_v_canjea_with_unknown_kid_refetches_keys_once(servicio, apple):
    """
    Given: Las claves de Apple ya en caché, y Apple que rota a una clave nueva
    When: Llega un id_token con el kid nuevo (pasada la espera entre recargas)
    Then: Se vuelven a pedir las claves una vez, y vale
    """
    await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)
    assert apple.claves_pedidas == [APPLE_KEYS_URL]
    nueva = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    apple.juego_de_claves = {"keys": [_jwk(CLAVE_DE_APPLE, "apple-1"), _jwk(nueva, "apple-2")]}
    apple.monotonic += ESPERA_ENTRE_RECARGAS + 1
    _con_id_token(apple, _id_token(clave=nueva, kid="apple-2"))

    identidad = await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)

    assert identidad.subject == SUB
    assert apple.claves_pedidas == [APPLE_KEYS_URL, APPLE_KEYS_URL]


async def test_v_canjea_with_known_kid_uses_cached_keys(servicio, apple):
    """
    Given: Las claves ya en caché
    When: Se canjean dos códigos con el mismo kid
    Then: Las claves se pidieron una sola vez (caché de 24 h)
    """
    await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)
    await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)

    assert apple.claves_pedidas == [APPLE_KEYS_URL]


async def test_v_canjea_with_kid_missing_after_refetch_raises(servicio, apple):
    """
    Given: Un kid que no está ni tras recargar
    When: Se canjea
    Then: AppleSignInError
    """
    apple.monotonic += ESPERA_ENTRE_RECARGAS + 1
    _con_id_token(apple, _id_token(kid="desconocido"))

    with pytest.raises(AppleSignInError):
        await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)


async def test_v_keys_client_caches_the_set_for_24_hours():
    """
    Given: El cliente de las claves de producción
    When: Se mira su configuración
    Then: El juego entero en caché 24 horas, de la URL de Apple
    """
    claves = cliente_de_las_claves()

    assert claves.uri == APPLE_KEYS_URL
    assert claves.jwk_set_cache is not None
    assert claves.jwk_set_cache.lifespan == VIGENCIA_DE_LAS_CLAVES == 86400


@pytest.mark.parametrize(
    ("valor", "verificado"),
    [
        (True, True),
        ("true", True),
        ("false", False),
        (False, False),
        ("True", False),
        (1, False),
        ("yes", False),
        (None, False),
    ],
)
async def test_v_canjea_with_email_verified_variants_only_true_counts(
    servicio, apple, valor, verificado
):
    """
    Given: email_verified con cada forma posible
    When: Se canjea
    Then: Solo True o "true" cuentan como verificado
    """
    _con_id_token(apple, _id_token(email_verified=valor))

    identidad = await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)

    assert identidad.email_verified is verificado


@pytest.mark.parametrize(
    ("valor", "privado"),
    [("true", True), (True, True), ("false", False), (None, False), ("1", False)],
)
async def test_v_canjea_with_private_email_variants_only_true_counts(
    servicio, apple, valor, privado
):
    """
    Given: is_private_email con cada forma
    When: Se canjea
    Then: Solo True o "true" cuentan
    """
    _con_id_token(apple, _id_token(is_private_email=valor))

    identidad = await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)

    assert identidad.is_private_email is privado


@pytest.mark.parametrize("correo", [None, "", "   ", 7])
async def test_v_canjea_without_email_returns_identity_without_email(servicio, apple, correo):
    """
    Given: Un id_token sin correo (o vacío, o que no es texto)
    When: Se canjea
    Then: La identidad, sin correo y sin verificar: con el vínculo hecho basta el sub;
          sin él, quien resuelve la cuenta lo rechaza (APPLE_EMAIL_MISSING)
    """
    _con_id_token(apple, _id_token(email=correo))

    identidad = await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)

    assert identidad.subject == SUB
    assert identidad.email is None
    assert identidad.email_verified is False


# --- R: la revocación ---


@pytest.mark.parametrize("client_id", [SERVICES_ID, BUNDLE_ID])
async def test_r_revoca_with_known_client_posts_refresh_token_hint(servicio, apple, client_id):
    """
    Given: Un refresh token de la web o de iOS
    When: Se revoca
    Then: POST a /auth/revoke con ese client id, su secret, el token y el hint
    """
    await servicio.revoca(REFRESH, client_id)

    assert str(apple.peticiones[0].url) == APPLE_REVOKE_URL
    formulario = apple.formulario()
    assert formulario["client_id"] == client_id
    assert formulario["token"] == REFRESH
    assert formulario["token_type_hint"] == "refresh_token"
    claims = jwt.decode(
        formulario["client_secret"],
        CLAVE_P8.public_key(),
        algorithms=["ES256"],
        audience=APPLE_ISSUER,
        options={"verify_exp": False, "verify_iat": False},
    )
    assert claims["sub"] == client_id


async def test_r_revoca_with_unknown_client_refuses_without_calling(servicio, apple):
    """
    Given: Un client id que no es ninguno de los nuestros
    When: Se revoca
    Then: AppleRevocacionImposibleError (no saldrá nunca), sin llamar a Apple
    """
    with pytest.raises(AppleRevocacionImposibleError):
        await servicio.revoca(REFRESH, "com.otra.app")
    assert apple.peticiones == []


async def test_r_revoca_with_unusable_client_secret_is_impossible(servicio, apple, monkeypatch):
    """
    Given: Un client secret que no se puede firmar
    When: Se revoca
    Then: AppleRevocacionImposibleError, sin llamar a Apple
    """

    def _no_firma(client_id):
        raise ValueError("bad key")

    monkeypatch.setattr(servicio, "client_secret", _no_firma)

    with pytest.raises(AppleRevocacionImposibleError):
        await servicio.revoca(REFRESH, SERVICES_ID)
    assert apple.peticiones == []


@pytest.mark.parametrize("fallo", [httpx.Response(503), httpx.ConnectError("x")])
async def test_r_revoca_transient_failures_are_not_impossible(servicio, apple, fallo):
    """
    Given: Apple caído o sin red
    When: Se revoca
    Then: AppleSignInError, NO imposible: se reintenta
    """
    apple.respuesta_del_revoke = fallo

    with pytest.raises(AppleSignInError) as error:
        await servicio.revoca(REFRESH, SERVICES_ID)
    assert not isinstance(error.value, AppleRevocacionImposibleError)


@pytest.mark.parametrize(
    "fallo", [httpx.Response(400), httpx.Response(503), httpx.ConnectError("x")]
)
async def test_r_revoca_with_apple_failure_raises(servicio, apple, fallo):
    """
    Given: Apple responde con error o no responde
    When: Se revoca
    Then: AppleSignInError (quien llama lo encola para reintentarlo)
    """
    apple.respuesta_del_revoke = fallo

    with pytest.raises(AppleSignInError):
        await servicio.revoca(REFRESH, SERVICES_ID)


# --- L: el log ---


async def test_l_failures_never_log_code_tokens_email_or_sub(servicio, apple, caplog):
    """
    Given: Un canje que falla por estado, otro por id_token malo y una revocación fallida
    When: Se registran sus avisos
    Then: Ni el código, ni los tokens, ni el correo, ni el sub en el log
    """
    caplog.set_level(logging.DEBUG, logger=modulo.__name__)
    apple.respuesta_del_token = httpx.Response(400, text=f"invalid_grant {CODIGO} {CORREO}")
    with pytest.raises(AppleSignInError):
        await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)
    _con_id_token(apple, _id_token(aud="com.otra.app"))
    with pytest.raises(AppleSignInError):
        await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)
    apple.respuesta_del_revoke = httpx.Response(400, text=REFRESH)
    with pytest.raises(AppleSignInError):
        await servicio.revoca(REFRESH, SERVICES_ID)

    texto = caplog.text
    assert caplog.records, "los fallos se avisan"
    for secreto in (CODIGO, REFRESH, CORREO, SUB, RAW_NONCE):
        assert secreto not in texto


async def test_l_errors_never_carry_code_or_tokens(servicio, apple):
    """
    Given: Un canje que falla
    When: Se mira el error
    Then: El mensaje no lleva el código ni el correo
    """
    apple.respuesta_del_token = httpx.Response(400)

    with pytest.raises(AppleSignInError) as error:
        await servicio.canjea(CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE)

    assert CODIGO not in str(error.value)


async def test_c_desde_settings_with_escaped_key_and_list_builds_usable_config():
    """
    Given: Los settings con la .p8 en una línea (\\n literales) y dos vueltas con espacios
    When: Se construye la configuración y el servicio
    Then: La clave se normaliza (el servicio arranca) y las vueltas quedan en lista
    """
    ajustes = types.SimpleNamespace(
        APPLE_TEAM_ID=f" {TEAM_ID} ",
        APPLE_KEY_ID=KEY_ID,
        APPLE_PRIVATE_KEY=PEM_P8.strip().replace("\n", "\\n"),
        APPLE_SERVICES_ID=SERVICES_ID,
        APPLE_BUNDLE_ID=BUNDLE_ID,
        APPLE_REDIRECT_URI=f"{VUELTA} , {VUELTA_VIEJA}",
    )

    configuracion = ConfiguracionDeApple.desde_settings(ajustes)

    assert configuracion.team_id == TEAM_ID
    assert configuracion.redirect_uris == (VUELTA, VUELTA_VIEJA)
    assert PEM_P8.strip()[30:60] not in repr(configuracion)
    AppleSignInService(configuracion, claves=cliente_de_las_claves())


# --- N: el nonce de la hoja nativa (PR 7a) ---
#   cliente | id_token del canje | identity_token de la hoja           | resultado
#   NATIVO  | con nonce bueno    | (cualquiera, o ninguno)             | vale; la hoja ni se mira
#   NATIVO  | sin nonce          | ninguno                             | AppleSignInError
#   NATIVO  | sin nonce          | aud bundle, nonce bueno, mismo sub  | vale
#   NATIVO  | sin nonce          | otro sub / nonce malo / sin nonce /  | AppleSignInError
#           |                    | aud del Services ID / mal firmado   |
#   WEB     | sin nonce          | uno bueno                           | AppleSignInError (nunca)


def _de_la_hoja(**cambios) -> str:
    return _id_token(**{"aud": BUNDLE_ID, **cambios})


async def _canje_nativo(servicio, identity_token=None):
    return await servicio.canjea(
        CODIGO, cliente=ClienteDeApple.NATIVO, raw_nonce=RAW_NONCE, identity_token=identity_token
    )


@pytest.mark.parametrize("hoja", [None, "basura"], ids=["sin hoja", "hoja basura"])
async def test_n_native_exchange_with_nonce_ignores_the_identity_token(servicio, apple, hoja):
    """
    Given: El id_token del canje nativo con su nonce bueno
    When: Se canjea con o sin identity token (aunque sea basura)
    Then: Vale, con el sub del canje
    """
    _con_id_token(apple, _id_token(aud=BUNDLE_ID))

    identidad = await _canje_nativo(servicio, hoja)

    assert identidad.subject == SUB


async def test_n_native_exchange_without_nonce_nor_identity_token_raises(servicio, apple):
    """
    Given: El id_token del canje nativo sin nonce, y sin identity token
    When: Se canjea
    Then: AppleSignInError
    """
    _con_id_token(apple, _id_token(aud=BUNDLE_ID, nonce=None))

    with pytest.raises(AppleSignInError):
        await _canje_nativo(servicio)


async def test_n_native_exchange_without_nonce_uses_a_good_identity_token(servicio, apple):
    """
    Given: El id_token del canje nativo sin nonce y el de la hoja con el nonce bueno
    When: Se canjea
    Then: Vale, con el sub y el correo del canje
    """
    _con_id_token(apple, _id_token(aud=BUNDLE_ID, nonce=None))

    identidad = await _canje_nativo(servicio, _de_la_hoja())

    assert (identidad.subject, identidad.email) == (SUB, CORREO)


@pytest.mark.parametrize(
    "hoja",
    [
        # Un atacante junta el código de la víctima con SU identity token (su sub)
        lambda: _de_la_hoja(sub="otro.sub.0001"),
        lambda: _de_la_hoja(nonce=hashlib.sha256(b"otro").hexdigest()),
        lambda: _de_la_hoja(nonce=None),
        _id_token,  # aud del Services ID
        lambda: _de_la_hoja(aud="com.otra.app"),
        lambda: _de_la_hoja(clave=OTRA_CLAVE_RSA),
        # Viejo: emitido hace 11 minutos (más el margen), aunque no haya caducado
        lambda: _de_la_hoja(iat=int(time.time()) - 11 * 60 - 61, exp=int(time.time()) + 600),
        lambda: _de_la_hoja(iat=int(time.time()) + 600),  # del futuro, más allá del margen
        lambda: _de_la_hoja(exp=int(time.time()) - 61),  # caducado
        lambda: _de_la_hoja(iat=None),
        lambda: _de_la_hoja(exp=None),
    ],
    ids=[
        "codigo ajeno con identity token propio (otro sub)",
        "nonce malo",
        "sin nonce",
        "aud web",
        "aud ajena",
        "mal firmado",
        "viejo",
        "iat futuro",
        "caducado",
        "sin iat",
        "sin exp",
    ],
)
async def test_n_native_exchange_without_nonce_and_bad_identity_token_raises(servicio, apple, hoja):
    """
    Given: El canje nativo sin nonce y un identity token que no vale para él (cada uno se
           construye al ejecutar el test, no al recogerlo)
    When: Se canjea
    Then: AppleSignInError
    """
    _con_id_token(apple, _id_token(aud=BUNDLE_ID, nonce=None))

    with pytest.raises(AppleSignInError):
        # Construido aquí, al ejecutarse: las horas (iat, exp) son las de ahora
        await _canje_nativo(servicio, hoja())


async def test_n_web_exchange_without_nonce_never_falls_back(servicio, apple):
    """
    Given: El id_token del canje WEB sin nonce
    When: Se canjea (aunque llegara un identity token bueno)
    Then: AppleSignInError: la web siempre trae el nonce en el canje
    """
    _con_id_token(apple, _id_token(nonce=None))

    with pytest.raises(AppleSignInError):
        await servicio.canjea(
            CODIGO, cliente=ClienteDeApple.WEB, raw_nonce=RAW_NONCE, identity_token=_id_token()
        )


# --- R2: RFC 7009 (revisión de PR 7a) ---


@pytest.mark.parametrize(
    "respuesta",
    [
        httpx.Response(400, json={"error": "invalid_grant"}),
        httpx.Response(400, json={"error": "invalid_token"}),
        httpx.Response(400, json={"error": "invalid_client"}),
    ],
    ids=["invalid_grant", "invalid_token", "invalid_client"],
)
async def test_r_revoca_with_any_400_is_a_failure_to_retry(servicio, apple, respuesta):
    """
    Given: Apple responde 400 al revocar (un token ya inválido daría 200, RFC 7009)
    When: Se revoca
    Then: AppleSignInError: la cola lo reintenta (y lo agota y avisa si sigue)
    """
    apple.respuesta_del_revoke = respuesta

    with pytest.raises(AppleSignInError):
        await servicio.revoca(REFRESH, SERVICES_ID)


@pytest.mark.parametrize(
    ("segundos_despues", "vale"),
    [(EDAD_MAXIMA_DEL_IDENTITY_TOKEN + 60, True), (EDAD_MAXIMA_DEL_IDENTITY_TOKEN + 61, False)],
    ids=["justo en el tope", "un segundo más"],
)
async def test_n_identity_token_age_uses_the_injected_clock(
    servicio, apple, reloj, segundos_despues, vale
):
    """
    Given: Un identity token emitido a una hora fija y el reloj del servicio fijado justo en
           el tope de 10 minutos (más el margen) o un segundo después (revisor M5)
    When: Se canjea sin nonce en el canje
    Then: En el tope vale; un segundo después, AppleSignInError
    """
    emitido = int(time.time()) - 30
    _con_id_token(apple, _id_token(aud=BUNDLE_ID, nonce=None))
    hoja = _de_la_hoja(iat=emitido, exp=emitido + 3600)
    reloj.ahora = float(emitido + segundos_despues)

    if vale:
        assert (await _canje_nativo(servicio, hoja)).subject == SUB
    else:
        with pytest.raises(AppleSignInError):
            await _canje_nativo(servicio, hoja)
