"""
El ticket de vuelta de Apple (ADR-060): el código sellado 5 minutos.

  T1 sella y abre: el código, from_app y el nombre si lo hay
  T2 a los 300 s vale; a los 301 s caduca
  T3 con la hora del futuro (más de 60 s) no vale
  T4 manipulado, de otra clave o un refresh token cifrado -> TicketInvalidoError
  T5 el ticket no lleva el código en claro y es seguro en una URL
"""

import json
from urllib.parse import quote

import pytest

from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
    CONTEXTO_SELLO_DE_VUELTA,
)
from src.modules.user.application.ports.sello_de_vuelta_port import TicketInvalidoError
from src.modules.user.infrastructure.security.cifrado_de_secretos import CifradoDeSecretos
from src.modules.user.infrastructure.security.sello_de_vuelta import SelloDeVuelta

CLAVE = bytes(range(32))
AHORA = 1_800_000_000.0
CODIGO = "c0de.apple-authorization-code"


class _Reloj:
    def __init__(self, ahora: float = AHORA):
        self.ahora = ahora

    def __call__(self) -> float:
        return self.ahora


def _sello(reloj: _Reloj, clave: bytes = CLAVE) -> SelloDeVuelta:
    return SelloDeVuelta(CifradoDeSecretos([clave]), reloj=reloj)


def test_t1_sella_with_name_opens_with_everything():
    """
    Given: Un código con nombre, desde la app
    When: Se sella y se abre
    Then: Vuelve todo
    """
    reloj = _Reloj()
    sello = _sello(reloj)

    vuelta = sello.abre(sello.sella(CODIGO, from_app=True, first_name="Ana", last_name="Ruiz"))

    assert vuelta.code == CODIGO
    assert vuelta.from_app is True
    assert vuelta.iat == int(AHORA)
    assert (vuelta.first_name, vuelta.last_name) == ("Ana", "Ruiz")


def test_t1_sella_without_name_opens_with_none():
    """
    Given: Un código sin nombre (no es la primera vez)
    When: Se sella y se abre
    Then: Sin nombre, from_app falso
    """
    sello = _sello(_Reloj())

    vuelta = sello.abre(sello.sella(CODIGO, from_app=False))

    assert vuelta.first_name is None and vuelta.last_name is None
    assert vuelta.from_app is False


@pytest.mark.parametrize(("pasados", "vale"), [(0, True), (300, True), (301, False), (3600, False)])
def test_t2_abre_after_seconds_expires_after_five_minutes(pasados, vale):
    """
    Given: Un ticket sellado ahora
    When: Se abre pasados unos segundos
    Then: Hasta 300 s vale; desde 301 s, TicketInvalidoError
    """
    reloj = _Reloj()
    sello = _sello(reloj)
    ticket = sello.sella(CODIGO, from_app=False)

    reloj.ahora = AHORA + pasados
    if vale:
        assert sello.abre(ticket).code == CODIGO
    else:
        with pytest.raises(TicketInvalidoError):
            sello.abre(ticket)


@pytest.mark.parametrize(("adelanto", "vale"), [(60, True), (61, False)])
def test_t3_abre_with_future_iat_rejects_beyond_clock_margin(adelanto, vale):
    """
    Given: Un ticket sellado por una instancia con el reloj adelantado
    When: Se abre
    Then: Hasta 60 s de adelanto vale; más, no
    """
    futuro = _Reloj(AHORA + adelanto)
    ticket = _sello(futuro).sella(CODIGO, from_app=False)
    sello = _sello(_Reloj())

    if vale:
        assert sello.abre(ticket).code == CODIGO
    else:
        with pytest.raises(TicketInvalidoError):
            sello.abre(ticket)


def test_t4_abre_with_tampered_ticket_raises():
    """
    Given: Un ticket con un carácter cambiado
    When: Se abre
    Then: TicketInvalidoError
    """
    sello = _sello(_Reloj())
    ticket = sello.sella(CODIGO, from_app=False)
    cambiado = ticket[:-2] + ("A" if ticket[-2] != "A" else "B") + ticket[-1]

    with pytest.raises(TicketInvalidoError):
        sello.abre(cambiado)


def test_t4_abre_with_other_key_raises():
    """
    Given: Un ticket de otra instalación (otra clave)
    When: Se abre
    Then: TicketInvalidoError
    """
    ticket = _sello(_Reloj(), clave=bytes(range(1, 33))).sella(CODIGO, from_app=False)

    with pytest.raises(TicketInvalidoError):
        _sello(_Reloj()).abre(ticket)


def test_t4_abre_with_encrypted_refresh_token_raises():
    """
    Given: Un JSON válido de ticket, pero cifrado en el contexto del refresh token
    When: Se abre como ticket
    Then: TicketInvalidoError: un contexto no vale por otro
    """
    cifrado = CifradoDeSecretos([CLAVE])
    datos = json.dumps({"code": CODIGO, "from_app": False, "iat": int(AHORA)})
    falso = cifrado.cifra(datos, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)

    with pytest.raises(TicketInvalidoError):
        _sello(_Reloj()).abre(falso)


@pytest.mark.parametrize(
    "datos",
    [
        {"from_app": False, "iat": int(AHORA)},
        {"code": "", "from_app": False, "iat": int(AHORA)},
        {"code": CODIGO, "from_app": "false", "iat": int(AHORA)},
        {"code": CODIGO, "from_app": False, "iat": True},
        {"code": CODIGO, "from_app": False, "iat": "1800000000"},
        {"code": CODIGO, "from_app": False, "iat": int(AHORA), "first_name": 7},
        ["no", "es", "un", "objeto"],
    ],
)
def test_t4_abre_with_malformed_payload_raises(datos):
    """
    Given: Un ticket bien cifrado con un contenido mal formado
    When: Se abre
    Then: TicketInvalidoError
    """
    cifrado = CifradoDeSecretos([CLAVE])
    ticket = cifrado.cifra(json.dumps(datos), contexto=CONTEXTO_SELLO_DE_VUELTA)

    with pytest.raises(TicketInvalidoError):
        _sello(_Reloj()).abre(ticket)


def test_t5_sella_hides_the_code_and_is_url_safe():
    """
    Given: Un ticket sellado
    When: Se mira
    Then: No contiene el código ni el nombre, y no cambia al ir en una URL
    """
    ticket = _sello(_Reloj()).sella(CODIGO, from_app=False, first_name="Ana")

    assert CODIGO not in ticket and "Ana" not in ticket
    assert quote(ticket, safe="") == ticket


@pytest.mark.parametrize(
    ("campo", "valor"),
    [("code", "c" * 513), ("first_name", "N" * 101), ("last_name", "A" * 101)],
)
def test_t6_sella_with_oversized_field_raises(campo, valor):
    """
    Given: Un código de más de 512 caracteres o un nombre de más de 100
    When: Se sella
    Then: ValueError: no se mete en una URL lo que Apple nunca manda
    """
    datos = {"code": CODIGO, "first_name": None, "last_name": None, campo: valor}

    with pytest.raises(ValueError):
        _sello(_Reloj()).sella(
            datos["code"],
            from_app=False,
            first_name=datos["first_name"],
            last_name=datos["last_name"],
        )


def test_t6_sella_with_fields_at_cap_round_trips():
    """
    Given: Código de 512 y nombres de 100 caracteres (los topes)
    When: Se sella y se abre
    Then: Vuelven iguales
    """
    sello = _sello(_Reloj())

    vuelta = sello.abre(
        sello.sella("c" * 512, from_app=False, first_name="N" * 100, last_name="A" * 100)
    )

    assert vuelta.code == "c" * 512 and vuelta.first_name == "N" * 100


@pytest.mark.parametrize(
    "datos",
    [
        {"code": "c" * 513, "from_app": False, "iat": int(AHORA)},
        {"code": CODIGO, "from_app": False, "iat": int(AHORA), "first_name": "N" * 101},
        {"code": CODIGO, "from_app": False, "iat": int(AHORA), "last_name": "A" * 101},
    ],
)
def test_t6_abre_with_oversized_field_raises(datos):
    """
    Given: Un ticket bien cifrado con un campo por encima del tope
    When: Se abre
    Then: TicketInvalidoError
    """
    ticket = CifradoDeSecretos([CLAVE]).cifra(json.dumps(datos), contexto=CONTEXTO_SELLO_DE_VUELTA)

    with pytest.raises(TicketInvalidoError):
        _sello(_Reloj()).abre(ticket)


def test_t6_abre_with_oversized_ticket_raises():
    """
    Given: Un ticket de más de 2048 caracteres
    When: Se abre
    Then: TicketInvalidoError
    """
    with pytest.raises(TicketInvalidoError):
        _sello(_Reloj()).abre("a" * 2049)


def test_t6_abre_with_oversized_ticket_does_not_try_to_decrypt():
    """
    Given: Un ticket de más de 2048 caracteres
    When: Se abre
    Then: Se rechaza sin llegar a descifrarlo
    """
    cifrado = CifradoDeSecretos([CLAVE])
    llamadas = []
    original = cifrado.descifra
    cifrado.descifra = lambda *a, **k: llamadas.append(1) or original(*a, **k)

    with pytest.raises(TicketInvalidoError):
        SelloDeVuelta(cifrado, reloj=_Reloj()).abre("k." + "A" * 2047)
    assert llamadas == []
