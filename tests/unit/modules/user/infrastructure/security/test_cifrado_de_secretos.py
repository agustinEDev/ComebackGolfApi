"""
El cifrado de secretos (ADR-060): AES-256-GCM con contexto y con id de clave para rotar.

  C1 cifra y descifra en el mismo contexto
  C2 un byte cambiado -> SecretoIlegibleError
  C3 otro contexto (un refresh token abierto como ticket) -> SecretoIlegibleError
  C4 otra clave -> SecretoIlegibleError
  C5 rotación: la nueva cifra, la vieja aún descifra lo suyo
  C6 el id de la clave no se puede cambiar por el de otra
  C7 dos cifrados del mismo texto son distintos (nonce aleatorio)
  C8 claves de longitud mala o ninguna -> ValueError
"""

import base64
import os

import pytest

from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
    CONTEXTO_SELLO_DE_VUELTA,
    SecretoIlegibleError,
)
from src.modules.user.infrastructure.security.cifrado_de_secretos import (
    CifradoDeSecretos,
    id_de_la_clave,
)

CLAVE_A = bytes(range(32))
CLAVE_B = bytes(range(1, 33))
TOKEN = "r.apple-refresh-token-de-prueba"


def _cambia_un_byte(cifrado: str) -> str:
    id_clave, cuerpo = cifrado.split(".", 1)
    crudo = bytearray(base64.urlsafe_b64decode(cuerpo + "=" * (-len(cuerpo) % 4)))
    crudo[-1] ^= 0x01
    return f"{id_clave}.{base64.urlsafe_b64encode(bytes(crudo)).rstrip(b'=').decode()}"


def test_c1_cifra_with_same_context_round_trips():
    """
    Given: Un texto cifrado con un contexto
    When: Se descifra con el mismo
    Then: Vuelve el texto, y el cifrado no lo contiene
    """
    cifrado = CifradoDeSecretos([CLAVE_A])

    sellado = cifrado.cifra(TOKEN, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)

    assert TOKEN not in sellado
    assert sellado.startswith(f"{id_de_la_clave(CLAVE_A)}.")
    assert cifrado.descifra(sellado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE) == TOKEN


def test_c2_descifra_with_tampered_byte_raises():
    """
    Given: Un cifrado con un bit cambiado
    When: Se descifra
    Then: SecretoIlegibleError (la etiqueta GCM no casa)
    """
    cifrado = CifradoDeSecretos([CLAVE_A])
    sellado = cifrado.cifra(TOKEN, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)

    with pytest.raises(SecretoIlegibleError):
        cifrado.descifra(_cambia_un_byte(sellado), contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)


def test_c3_descifra_with_other_context_raises():
    """
    Given: Un refresh token cifrado
    When: Se intenta abrir como si fuera un ticket de vuelta
    Then: SecretoIlegibleError: los datos asociados no casan
    """
    cifrado = CifradoDeSecretos([CLAVE_A])
    sellado = cifrado.cifra(TOKEN, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)

    with pytest.raises(SecretoIlegibleError):
        cifrado.descifra(sellado, contexto=CONTEXTO_SELLO_DE_VUELTA)


def test_c4_descifra_with_other_key_raises():
    """
    Given: Un cifrado con la clave A
    When: Lo descifra quien solo tiene la B
    Then: SecretoIlegibleError
    """
    sellado = CifradoDeSecretos([CLAVE_A]).cifra(TOKEN, contexto=CONTEXTO_SELLO_DE_VUELTA)

    with pytest.raises(SecretoIlegibleError):
        CifradoDeSecretos([CLAVE_B]).descifra(sellado, contexto=CONTEXTO_SELLO_DE_VUELTA)


def test_c5_rotation_with_new_key_first_reads_old_and_writes_new():
    """
    Given: Algo cifrado con la clave vieja, y la configuración rotada (nueva, vieja)
    When: Se descifra lo viejo y se cifra algo nuevo
    Then: Lo viejo se lee; lo nuevo sale con la clave nueva y la vieja sola no lo lee
    """
    viejo = CifradoDeSecretos([CLAVE_A]).cifra(TOKEN, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
    rotado = CifradoDeSecretos([CLAVE_B, CLAVE_A])

    assert rotado.descifra(viejo, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE) == TOKEN
    nuevo = rotado.cifra(TOKEN, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
    assert nuevo.startswith(f"{id_de_la_clave(CLAVE_B)}.")
    with pytest.raises(SecretoIlegibleError):
        CifradoDeSecretos([CLAVE_A]).descifra(nuevo, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)


def test_c6_descifra_with_swapped_key_id_raises():
    """
    Given: Un cifrado con la clave A al que se le pone el id de la B
    When: Lo descifra quien tiene las dos
    Then: SecretoIlegibleError (el id va en los datos asociados y la clave no casa)
    """
    ambas = CifradoDeSecretos([CLAVE_A, CLAVE_B])
    sellado = ambas.cifra(TOKEN, contexto=CONTEXTO_SELLO_DE_VUELTA)
    cuerpo = sellado.split(".", 1)[1]

    with pytest.raises(SecretoIlegibleError):
        ambas.descifra(f"{id_de_la_clave(CLAVE_B)}.{cuerpo}", contexto=CONTEXTO_SELLO_DE_VUELTA)


@pytest.mark.parametrize("basura", ["", "sin-punto", "deadbeef.", "zzzzzzzz.AAAA", "x.%%%"])
def test_c6_descifra_with_garbage_raises_readable_error(basura):
    """
    Given: Algo que no es un cifrado nuestro
    When: Se descifra
    Then: SecretoIlegibleError, nunca otra excepción
    """
    with pytest.raises(SecretoIlegibleError):
        CifradoDeSecretos([CLAVE_A]).descifra(basura, contexto=CONTEXTO_SELLO_DE_VUELTA)


def test_c7_cifra_twice_gives_different_outputs():
    """
    Given: El mismo texto
    When: Se cifra dos veces
    Then: Salen distintos (nonce aleatorio de 12 bytes)
    """
    cifrado = CifradoDeSecretos([CLAVE_A])

    assert cifrado.cifra(TOKEN, contexto=CONTEXTO_SELLO_DE_VUELTA) != cifrado.cifra(
        TOKEN, contexto=CONTEXTO_SELLO_DE_VUELTA
    )


@pytest.mark.parametrize("claves", [[], [b"corta"], [os.urandom(16)], [CLAVE_A, os.urandom(31)]])
def test_c8_constructor_with_bad_keys_raises(claves):
    """
    Given: Ninguna clave, o una que no es de 32 bytes
    When: Se crea el cifrado
    Then: ValueError
    """
    with pytest.raises(ValueError):
        CifradoDeSecretos(claves)


def test_c8_from_config_with_comma_list_uses_first_to_encrypt():
    """
    Given: APPLE_TOKEN_KEY con dos claves en base64
    When: Se crea desde la configuración
    Then: Cifra con la primera
    """
    valor = f"{base64.b64encode(CLAVE_B).decode()}, {base64.b64encode(CLAVE_A).decode()}"

    sellado = CifradoDeSecretos.desde_la_configuracion(valor).cifra(
        TOKEN, contexto=CONTEXTO_SELLO_DE_VUELTA
    )

    assert sellado.startswith(f"{id_de_la_clave(CLAVE_B)}.")
