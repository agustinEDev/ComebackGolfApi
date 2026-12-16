"""
Las estadísticas del perfil (ADR-068, artboard S-estadisticas): cuatro cifras enormes en
columnas (hándicap, que es la más ancha y lleva su tendencia en lima; mejor vuelta; birdies;
vueltas). Sin gráfico (Agustín, 16 dic 2026).
"""

from src.modules.share.application.textos_del_compartido import texto
from src.modules.share.domain.value_objects.instantanea import EstadisticasDelPerfil
from src.modules.share.infrastructure.imagen.base import (
    LIMA,
    TINTA_SOBRE_LIMA,
    Colores,
    ancho,
    t,
)
from src.modules.user.domain.value_objects.language import Language

# Las columnas, como en el canvas (1.55fr 1fr 1fr 1fr sobre 1072 px)
_X = (64, 429, 665, 900)
_MENOS = "\u2212"


def _decimal(valor: float, idioma: Language) -> str:
    """«14,2» en castellano, «14.2» en inglés; el menos, el tipográfico."""
    cifra = f"{abs(valor):.1f}"
    if idioma is Language.ES:
        cifra = cifra.replace(".", ",")
    return f"{_MENOS}{cifra}" if valor < 0 else cifra


def _flecha(x: float, y: float, baja: bool) -> str:
    """Una flecha hacia abajo (mejora) o hacia arriba."""
    camino = (
        "M10 3 V16 M4.5 10.5 L10 16 L15.5 10.5" if baja else "M10 17 V4 M4.5 9.5 L10 4 L15.5 9.5"
    )
    return (
        f'<g transform="translate({x} {y})"><path d="{camino}" fill="none" '
        f'stroke="{TINTA_SOBRE_LIMA}" stroke-width="2.6" stroke-linecap="round" '
        f'stroke-linejoin="round"/></g>'
    )


def estadisticas(c: Colores, datos: EstadisticasDelPerfil, idioma: Language) -> str:
    """El cuerpo de la imagen de unas estadísticas."""
    cifras = (
        ("handicap", _decimal(datos.handicap, idioma) if datos.handicap is not None else "—"),
        ("mejor_vuelta", str(datos.mejor_vuelta) if datos.mejor_vuelta is not None else "—"),
        ("birdies", str(datos.birdies)),
        ("vueltas", str(datos.vueltas)),
    )
    partes = []
    for i, (clave, valor) in enumerate(cifras):
        x = _X[i] if i == 0 else _X[i] + 24
        if i:
            partes.append(f'<rect x="{_X[i]}" y="250" width="1" height="200" fill="{c.linea}"/>')
        partes += [
            t(x, 266, texto(idioma, clave).upper(), 15, 800, c.suave, espaciado=1.5),
            t(x - 6, 400, valor, 150, 900, c.texto, espaciado=-6),
        ]
    if datos.tendencia is not None and datos.tendencia != 0:
        rotulo = texto(idioma, "tendencia", valor=_decimal(datos.tendencia, idioma))
        largo = ancho(rotulo, 800, 18) + 42
        partes += [
            f'<rect x="64" y="424" width="{largo:.1f}" height="34" rx="6" fill="{LIMA}"/>',
            _flecha(72, 431, datos.tendencia < 0),
            t(98, 447, rotulo, 18, 800, TINTA_SOBRE_LIMA),
        ]
    return "".join(partes)
