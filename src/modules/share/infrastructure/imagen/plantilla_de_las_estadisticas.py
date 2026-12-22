"""
Las estadísticas del perfil (ADR-069, artboard S-estadisticas): cuatro cifras enormes en
columnas (hándicap, que es la más ancha y lleva su tendencia en lima; mejor vuelta; birdies;
vueltas). Sin gráfico (Agustín, 16 dic 2026).
"""

from dataclasses import dataclass

from src.modules.share.application.textos_del_compartido import con_numero, texto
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
# Hasta dónde puede llegar la cifra de cada columna: la raya de la siguiente con aire, o el
# borde del contenido del papel (1136)
_HASTA = (413, 649, 884, 1136)
_MENOS = "\u2212"
_TAMANO, _ESPACIADO = 150, -6
# Por debajo de este cuerpo no se baja (no hace falta con las cifras que caben)
_TAMANO_MINIMO = 10


@dataclass(frozen=True)
class Cifra:
    """Una cifra colocada: su rótulo, su valor, dónde empieza, hasta dónde puede y su cuerpo."""

    clave: str
    # El número que decide el singular del rótulo («1 birdie»); None, siempre el plural
    cantidad: int | None
    valor: str
    x: float
    hasta: float
    tamano: int
    espaciado: float


def _hcp(valor: float, idioma: Language) -> str:
    """El hándicap: un índice negativo es «más» («+2,1»), como se dice en golf."""
    cifra = _decimal(abs(valor), idioma)
    return f"+{cifra}" if valor < 0 else cifra


def _que_quepa(valor: str, x: float, hasta: float) -> tuple[int, float]:
    """El cuerpo más grande (hasta 150) con el que la cifra cabe entre `x` y `hasta`."""
    tamano = _TAMANO
    while tamano > _TAMANO_MINIMO:
        espaciado = _ESPACIADO * tamano / _TAMANO
        # Sin el espaciado tras la última cifra: con el negativo, la tinta llega más allá
        # de lo que mide `ancho` (CodeRabbit, 22 dic)
        if x + ancho(valor, 900, tamano, espaciado) - espaciado <= hasta:
            return tamano, espaciado
        tamano -= 2
    return tamano, _ESPACIADO * tamano / _TAMANO


def columnas_de_las_cifras(datos: EstadisticasDelPerfil, idioma: Language) -> list[Cifra]:
    """Las cuatro cifras, cada una con el cuerpo que le deja su columna."""
    vueltas = f"{datos.vueltas}+" if datos.vueltas_con_tope else str(datos.vueltas)
    valores = (
        ("handicap", None, _hcp(datos.handicap, idioma) if datos.handicap is not None else "—"),
        (
            "mejor_vuelta",
            None,
            str(datos.mejor_vuelta) if datos.mejor_vuelta is not None else "—",
        ),
        ("birdies", datos.birdies, str(datos.birdies)),
        # Con el tope («100+») ya son más de una: en plural
        ("vueltas", datos.vueltas, vueltas),
    )
    cifras = []
    for i, (clave, cantidad, valor) in enumerate(valores):
        x = (_X[i] if i == 0 else _X[i] + 24) - 6
        tamano, espaciado = _que_quepa(valor, x, _HASTA[i])
        cifras.append(Cifra(clave, cantidad, valor, x, _HASTA[i], tamano, espaciado))
    return cifras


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
    partes = []
    for i, cifra in enumerate(columnas_de_las_cifras(datos, idioma)):
        if i:
            partes.append(f'<rect x="{_X[i]}" y="250" width="1" height="200" fill="{c.linea}"/>')
        partes += [
            t(
                cifra.x + 6,
                266,
                con_numero(idioma, cifra.clave, cifra.cantidad).upper(),
                15,
                800,
                c.suave,
                espaciado=1.5,
            ),
            t(cifra.x, 400, cifra.valor, cifra.tamano, 900, c.texto, espaciado=cifra.espaciado),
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
