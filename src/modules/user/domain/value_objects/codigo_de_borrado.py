"""
El código de 6 cifras que confirma el borrado de una cuenta sin contraseña (1 dic 2026).

Las cuentas solo de Google no tienen contraseña con la que confirmar: se les manda un
código por correo. Se guarda su bcrypt (el mismo hasher que las contraseñas), nunca el
código: un SHA-256 de un millón de valores posibles se invierte al momento, y CodeQL lo
marca como hash débil de un secreto. El bcrypt lo pide el caso de uso fuera de la
transacción (BE #283), y la entidad solo recibe el hash.
"""

import secrets

from src.modules.user.domain.ports.password_hasher import hasher_de_contrasenas

CIFRAS_DEL_CODIGO = 6


def genera_el_codigo() -> str:
    """Un código nuevo de 6 cifras, al azar criptográfico (con ceros a la izquierda)."""
    return f"{secrets.randbelow(10**CIFRAS_DEL_CODIGO):0{CIFRAS_DEL_CODIGO}d}"


def hash_del_codigo(codigo: str) -> str:
    """El bcrypt del código, con su sal: lo que se guarda."""
    return hasher_de_contrasenas().hash(codigo)


def codigo_casa(codigo: str, guardado: str) -> bool:
    """Si el código casa con el hash guardado (en tiempo constante, lo hace bcrypt)."""
    return hasher_de_contrasenas().matches(codigo, guardado)
