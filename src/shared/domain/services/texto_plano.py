"""
Texto de un usuario, listo para un correo en texto plano al buzón de la app.

Lo comparten el formulario de contacto (6 nov 2026) y las denuncias de jugadores (1 dic
2026): sin caracteres de control, para que nadie parta el asunto ni falsee las líneas
del cuerpo. No se escapa nada: el correo es solo texto, sin HTML que interpretar.
"""

import re
import unicodedata

# Saltos de línea y demás caracteres de control: fuera de una línea (asunto, nombre)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
# En el cuerpo se conservan los saltos de línea y los tabuladores
_CONTROL_EN_EL_CUERPO = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def en_una_linea(texto: str, si_queda_vacio: str) -> str:
    """Sin saltos, caracteres de control ni invisibles (Cc, Cf: los que dan la vuelta
    al texto o no se ven), y sin espacios dobles. Si no queda nada, `si_queda_vacio`."""
    sin_control = _CONTROL.sub(" ", texto)
    visible = "".join(c for c in sin_control if unicodedata.category(c) not in ("Cc", "Cf"))
    return " ".join(visible.split()) or si_queda_vacio


def cuerpo_sin_control(texto: str) -> str:
    """El texto de varias líneas, sin caracteres de control salvo saltos y tabuladores."""
    return _CONTROL_EN_EL_CUERPO.sub("", texto)
