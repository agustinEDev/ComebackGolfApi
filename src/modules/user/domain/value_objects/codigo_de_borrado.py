"""
El código de 6 cifras por correo de las cuentas sin contraseña (1 dic 2026; ADR-061).

Las cuentas solo de un proveedor (Google, Apple) no tienen contraseña con la que confirmar:
se les manda un código por correo. Se guarda su bcrypt (el mismo hasher que las
contraseñas), nunca el código: un SHA-256 de un millón de valores posibles se invierte al
momento, y CodeQL lo marca como hash débil de un secreto. El bcrypt lo pide el caso de uso
fuera de la transacción (BE #283), y la entidad solo recibe el hash.

Sirve para dos cosas (ADR-061), y un código de una no vale para la otra: lo que se cifra
lleva delante su propósito, salvo el de borrar la cuenta, que se queda como salió en la
2.85.0 (el código tal cual: los que ya se mandaron siguen valiendo). Cada uno tiene además
su propia casilla en la cuenta (`deletion_code_*` y `reauth_code_*`): pedir, fallar o gastar
uno no toca el otro.
"""

import secrets
from enum import StrEnum

from src.modules.user.domain.ports.password_hasher import hasher_de_contrasenas

CIFRAS_DEL_CODIGO = 6


class PropositoDelCodigo(StrEnum):
    """Para qué se pidió el código."""

    # Confirmar el borrado de la cuenta (ADR-059)
    BORRAR_LA_CUENTA = "delete_account"
    # Dejar la marca de /auth/reauthenticate, para vincular o desvincular (ADR-061)
    REAUTENTICAR = "reauthenticate"


def genera_el_codigo() -> str:
    """Un código nuevo de 6 cifras, al azar criptográfico (con ceros a la izquierda)."""
    return f"{secrets.randbelow(10**CIFRAS_DEL_CODIGO):0{CIFRAS_DEL_CODIGO}d}"


def _lo_que_se_cifra(codigo: str, proposito: PropositoDelCodigo) -> str:
    """El código con su propósito delante; el de borrar, tal cual (los de la 2.85.0)."""
    if proposito == PropositoDelCodigo.BORRAR_LA_CUENTA:
        return codigo
    return f"{proposito.value}:{codigo}"


def hash_del_codigo(
    codigo: str, proposito: PropositoDelCodigo = PropositoDelCodigo.BORRAR_LA_CUENTA
) -> str:
    """El bcrypt del código para ese propósito, con su sal: lo que se guarda."""
    return hasher_de_contrasenas().hash(_lo_que_se_cifra(codigo, proposito))


def codigo_casa(
    codigo: str,
    guardado: str,
    proposito: PropositoDelCodigo = PropositoDelCodigo.BORRAR_LA_CUENTA,
) -> bool:
    """Si el código casa con el hash guardado PARA ESE propósito (en tiempo constante, lo
    hace bcrypt)."""
    return hasher_de_contrasenas().matches(_lo_que_se_cifra(codigo, proposito), guardado)
