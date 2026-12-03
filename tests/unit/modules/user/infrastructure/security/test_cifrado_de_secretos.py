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


def test_c9_constructor_with_duplicate_key_raises():
    """
    Given: La misma clave dos veces en APPLE_TOKEN_KEY (mismo id)
    When: Se crea el cifrado
    Then: ValueError: el id no diría cuál es cuál
    """
    with pytest.raises(ValueError):
        CifradoDeSecretos([CLAVE_A, CLAVE_B, CLAVE_A])


@pytest.mark.parametrize("ruido", ["+", "/", "=", " ", "\n", "!"])
def test_c10_descifra_with_non_base64url_characters_raises(ruido):
    """
    Given: Un cifrado bueno con un carácter que no es de base64url en medio
    When: Se descifra
    Then: SecretoIlegibleError (la decodificación es estricta, no se salta nada)
    """
    cifrado = CifradoDeSecretos([CLAVE_A])
    sellado = cifrado.cifra(TOKEN, contexto=CONTEXTO_SELLO_DE_VUELTA)
    id_clave, cuerpo = sellado.split(".", 1)

    with pytest.raises(SecretoIlegibleError):
        cifrado.descifra(
            f"{id_clave}.{cuerpo[:10]}{ruido}{cuerpo[10:]}", contexto=CONTEXTO_SELLO_DE_VUELTA
        )


def test_c11_descifra_with_oversized_input_raises_without_decoding(monkeypatch):
    """
    Given: Un texto enorme (más del tope) con un id de clave válido
    When: Se descifra
    Then: SecretoIlegibleError, sin llegar a decodificarlo
    """
    from src.modules.user.infrastructure.security import cifrado_de_secretos as modulo

    cifrado = CifradoDeSecretos([CLAVE_A])
    llamadas = []
    monkeypatch.setattr(modulo, "_de_b64", lambda t: llamadas.append(t) or b"")
    enorme = f"{id_de_la_clave(CLAVE_A)}.{'A' * (modulo.LONGITUD_MAXIMA_DEL_CIFRADO + 1)}"

    with pytest.raises(SecretoIlegibleError):
        cifrado.descifra(enorme, contexto=CONTEXTO_SELLO_DE_VUELTA)
    assert llamadas == []


def test_c11_cifra_long_token_round_trips_within_cap():
    """
    Given: Un texto de 1 KB (un refresh token largo)
    When: Se cifra y se descifra
    Then: Cabe en el tope y vuelve igual
    """
    from src.modules.user.infrastructure.security import cifrado_de_secretos as modulo

    cifrado = CifradoDeSecretos([CLAVE_A])
    largo = "r" * 1024
    sellado = cifrado.cifra(largo, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)

    assert len(sellado) <= modulo.LONGITUD_MAXIMA_DEL_CIFRADO
    assert cifrado.descifra(sellado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE) == largo


@pytest.mark.parametrize("texto", ["ab+c", "ab/c", "abc=", "ab c", "a"])
def test_c10_base64url_decoding_is_strict(texto):
    """
    Given: Un texto con caracteres de base64 estándar, relleno, espacios o mal cortado
    When: Se decodifica como base64url sin relleno
    Then: ValueError (no se acepta otra forma de escribir el mismo cifrado)
    """
    from src.modules.user.infrastructure.security.cifrado_de_secretos import _de_b64

    with pytest.raises(ValueError):
        _de_b64(texto)
