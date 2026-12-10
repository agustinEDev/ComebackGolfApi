"""
El token de los enlaces (ADR-066): `b64url(id) + "." + b64url(HMAC-SHA256(k, id)[:16])`,
con `k = HKDF(SECRET_KEY, info="invite-links/v1")`.

| Caso | Situación                                     | Resultado                      |
|------|-----------------------------------------------|--------------------------------|
| T1   | Firmar y comprobar                            | Vuelve el mismo id             |
| T2   | Forma del token                               | 22 + "." + 22, sin relleno     |
| T3   | Firmado con otra clave                        | None                           |
| T4   | MAC o id cambiados (un carácter)              | None                           |
| T5   | Sin punto, vacío, largo, base64 roto, cortos  | None, sin excepción            |
| T6   | La clave no es la de la sesión (HKDF)         | MAC distinto del HMAC directo  |
"""

import base64
import hashlib
import hmac

import pytest

from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId
from src.modules.invite_link.infrastructure.security.hmac_invite_link_signer import (
    HmacInviteLinkSigner,
)

CLAVE = "una-clave-de-prueba-larga-de-verdad-0123456789"


def test_sign_then_verify_returns_same_id():
    """
    Given: un id de enlace
    When: se firma y se comprueba el token
    Then: vuelve el mismo id
    """
    firma = HmacInviteLinkSigner(CLAVE)
    link_id = InviteLinkId.generate()

    assert firma.verify(firma.sign(link_id)) == link_id


def test_sign_produces_two_unpadded_base64url_parts():
    """
    Given: un id de enlace
    When: se firma
    Then: dos partes base64url de 22 caracteres sin relleno, separadas por un punto
    """
    token = HmacInviteLinkSigner(CLAVE).sign(InviteLinkId.generate())

    id_, mac = token.split(".")
    assert len(id_) == 22 and len(mac) == 22
    assert "=" not in token and "+" not in token and "/" not in token


def test_verify_token_signed_with_other_key_returns_none():
    """
    Given: un token firmado con otra clave
    When: se comprueba
    Then: None
    """
    token = HmacInviteLinkSigner("otra-clave-distinta-0123456789-abcdef").sign(
        InviteLinkId.generate()
    )

    assert HmacInviteLinkSigner(CLAVE).verify(token) is None


@pytest.mark.parametrize("parte", [0, 1])
def test_verify_tampered_token_returns_none(parte):
    """
    Given: un token bueno con un carácter cambiado en el id o en el MAC
    When: se comprueba
    Then: None
    """
    firma = HmacInviteLinkSigner(CLAVE)
    partes = firma.sign(InviteLinkId.generate()).split(".")
    trozo = partes[parte]
    partes[parte] = ("B" if trozo[0] == "A" else "A") + trozo[1:]

    assert firma.verify(".".join(partes)) is None


@pytest.mark.parametrize(
    "token",
    [
        "",
        "sinpunto",
        ".",
        "a.b",
        "a.b.c",
        "x" * 500,
        "!!!!.????",
        "AAAA.AAAA",
        "é" * 22 + "." + "é" * 22,
    ],
)
def test_verify_malformed_token_returns_none(token):
    """
    Given: un token sin forma
    When: se comprueba
    Then: None, sin excepción
    """
    assert HmacInviteLinkSigner(CLAVE).verify(token) is None


def test_mac_uses_derived_key_not_raw_secret():
    """
    Given: un id firmado
    When: se compara su MAC con el HMAC hecho directamente con la clave del servidor
    Then: no coinciden: la clave se deriva con HKDF (info «invite-links/v1»)
    """
    link_id = InviteLinkId.generate()
    mac = HmacInviteLinkSigner(CLAVE).sign(link_id).split(".")[1]
    directo = hmac.new(CLAVE.encode(), link_id.value.bytes, hashlib.sha256).digest()[:16]

    assert mac != base64.urlsafe_b64encode(directo).rstrip(b"=").decode()


def test_verify_non_canonical_encoding_returns_none():
    """
    Given: un token bueno y sus variantes con otro último carácter que decodifica a los
           mismos bytes (los bits sobrantes del base64)
    When: se comprueban
    Then: solo vale el canónico: cada enlace tiene un único token
    """
    firma = HmacInviteLinkSigner(CLAVE)
    token = firma.sign(InviteLinkId.generate())
    id_, mac = token.split(".")
    alfabeto = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"

    variantes = [
        f"{id_[:-1]}{c}.{mac}"
        for c in alfabeto
        if c != id_[-1]
        and base64.urlsafe_b64decode(id_[:-1] + c + "==") == base64.urlsafe_b64decode(id_ + "==")
    ] + [
        f"{id_}.{mac[:-1]}{c}"
        for c in alfabeto
        if c != mac[-1]
        and base64.urlsafe_b64decode(mac[:-1] + c + "==") == base64.urlsafe_b64decode(mac + "==")
    ]

    assert variantes, "debería haber variantes no canónicas"
    assert all(firma.verify(v) is None for v in variantes)
    assert firma.verify(token) is not None
