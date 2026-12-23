"""
Nombre federativo - Domain Layer

Las reglas para comparar el nombre de una cuenta con el de una ficha de la
federación. La federación no normaliza lo que guarda (hay fichas con tildes, sin
ellas y en mayúsculas y minúsculas mezcladas), así que se comparan siempre los
dos lados ya normalizados.

Dos comparaciones, con consecuencias distintas:

- **Idéntico** (`mismo_nombre`): el hándicap de esa ficha se guarda sin que
  nadie lo confirme (al entrar, en el refresco de una competición...).
- **Compatible** (`es_compatible`): la ficha se le ENSEÑA al jugador para que
  diga si es la suya; nunca se le asigna sola. Es compatible si todas las
  palabras del nombre de la cuenta están en la ficha: un segundo nombre de más
  (`LUCAS MARIA ...`) o un guion (`Prado-Torres` / `PRADO TORRES`) dejaban sin
  hándicap a quien la federación sí tenía (decidido con Agustín, 23 dic 2026).
"""

import re
import unicodedata
from collections import Counter

# Centinelas para apartar la eñe mientras se borran los diacríticos. Son
# caracteres de control: no pueden aparecer en un nombre real
_CENTINELA_ENIE = "\x00"
_CENTINELA_ENIE_MAYUSCULA = "\x01"

# Lo que separa palabras al trocear: todo lo que no sea letra o cifra (guiones,
# comas, apóstrofos, puntos). `\w` con Unicode deja pasar la eñe
_SEPARADORES = re.compile(r"[^\w]+|_+")

# Con una sola palabra («García») sería compatible media federación
_PALABRAS_MINIMAS = 2


def sin_diacriticos(texto: str) -> str:
    """
    El texto sin acentos ni diacríticos (tampoco la eñe) y sin espacios de más.

    Es la normalización para construir una CONSULTA. Para comparar nombres,
    `normalizar_para_comparar`, que conserva la eñe.
    """
    if not texto:
        return ""
    texto_limpio = re.sub(r"\s+", " ", texto.strip())
    nfd = unicodedata.normalize("NFD", texto_limpio)
    return "".join(char for char in nfd if unicodedata.category(char) != "Mn")


def normalizar_para_comparar(texto: str) -> str:
    """
    El nombre sin tildes ni espacios de más, pero con sus eñes.

    La eñe no es un acento, es otra letra: `Peña` y `Pena` son dos apellidos, no
    dos grafías del mismo. Casar a dos personas distintas se propagaría a los
    partidos, porque el hándicap que casa alimenta el reparto de golpes.
    """
    if not texto:
        return ""
    # A NFC primero: la eñe podría venir ya descompuesta (n + U+0303), y entonces
    # el reemplazo de abajo no la vería
    texto_nfc = unicodedata.normalize("NFC", texto)
    protegido = texto_nfc.replace("ñ", _CENTINELA_ENIE).replace("Ñ", _CENTINELA_ENIE_MAYUSCULA)
    normalizado = sin_diacriticos(protegido)
    return normalizado.replace(_CENTINELA_ENIE, "ñ").replace(_CENTINELA_ENIE_MAYUSCULA, "Ñ")


def mismo_nombre(nombre_de_la_cuenta: str, nombre_de_la_ficha: str) -> bool:
    """Si los dos nombres son idénticos una vez normalizados (y no están vacíos)."""
    de_la_ficha = normalizar_para_comparar(nombre_de_la_ficha).upper()
    return (
        bool(de_la_ficha) and de_la_ficha == normalizar_para_comparar(nombre_de_la_cuenta).upper()
    )


def palabras_del_nombre(nombre: str) -> list[str]:
    """Las palabras del nombre, normalizadas y en mayúsculas; el guion las separa."""
    normalizado = normalizar_para_comparar(nombre).upper()
    return [palabra for palabra in _SEPARADORES.split(normalizado) if palabra]


def es_compatible(nombre_de_la_cuenta: str, nombre_de_la_ficha: str) -> bool:
    """
    Si la ficha puede ser la del dueño de la cuenta: todas las palabras del
    nombre de la cuenta están en la ficha, tantas veces como aparezcan.

    El orden no cuenta (la federación también guarda `APELLIDOS, NOMBRE`) y la
    ficha puede traer palabras de más (un segundo nombre). Al revés no: si a la
    cuenta le sobra una palabra que la ficha no tiene, no es compatible.
    """
    de_la_cuenta = Counter(palabras_del_nombre(nombre_de_la_cuenta))
    if sum(de_la_cuenta.values()) < _PALABRAS_MINIMAS:
        return False
    de_la_ficha = Counter(palabras_del_nombre(nombre_de_la_ficha))
    return all(de_la_ficha[palabra] >= veces for palabra, veces in de_la_cuenta.items())
