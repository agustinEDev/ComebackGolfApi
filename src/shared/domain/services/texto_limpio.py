"""
La limpieza de los nombres que se escriben a mano (#540): el de un torneo, el de una
partida rápida y los de sus invitados y huecos, la misma al guardarse (ADR-066).

Fuera etiquetas HTML y caracteres invisibles (de control y de formato), sin escapar el
`&`, y con los espacios normalizados. Lo que no es una etiqueta se queda: «Hcp < 10».
"""

import re
import unicodedata

# Solo etiquetas de verdad (`<b>`, `</script>`, `<img src=x>`): «Hcp < 10» o
# «Copa <3 amigos>» no lo son. [^<>]* sin retroceso polinómico (ReDoS)
_ETIQUETA = re.compile(r"</?[A-Za-z][^<>]*>")
# Lo que queda de una etiqueta sin cerrar («Copa <img src=x onerror=…»): fuera
# el `<` que la abre. «Hcp < 10» y «<3» no lo tienen pegado y se quedan
_APERTURA = re.compile(r"<(?=[A-Za-z/!?])")
# Riesgo aceptado: los que se parecen a `<` (U+FF1C, U+FE64) se quedan; el navegador no
# los toma por etiqueta y aquí no se aplica NFKC


def _sin_etiquetas(texto: str) -> str:
    """Hasta que no quede ninguna: anidadas, una pasada dejaba un `<script>` (/code-review)."""
    while (limpio := _ETIQUETA.sub("", texto)) != texto:
        texto = limpio
    # También las aperturas, hasta que no quede ninguna: en «<<script» quitar una dejaba la
    # otra pegada a la letra (CodeRabbit)
    while (limpio := _APERTURA.sub("", texto)) != texto:
        texto = limpio
    return texto


def _sin_invisibles(texto: str) -> str:
    """Fuera los de control y los de formato (anchura cero, dirección): Cc y Cf.

    Los espacios en blanco se quedan: luego se normalizan a uno solo.
    """
    return "".join(c for c in texto if c.isspace() or unicodedata.category(c) not in ("Cc", "Cf"))


def limpia_texto(texto: str) -> str:
    """
    El texto sin etiquetas ni invisibles, con un solo espacio entre palabras y ninguno en
    los extremos. Primero los invisibles: uno entre `<` y `script` escondía la etiqueta y,
    quitado después, la recomponía (revisor).
    """
    return " ".join(_sin_etiquetas(_sin_invisibles(texto)).split())
