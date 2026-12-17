"""
La tarjeta de un jugador en miniatura (ADR-068, artboard S-tarjeta): a la izquierda, el bruto
enorme con el neto respecto al par y los puntos; a la derecha, la ida y la vuelta hoyo a
hoyo con su par, sus golpes (eagle, birdie, bogey y doble bogey con su símbolo) y sus puntos
Stableford, y la leyenda. Una raya, «—» y cero puntos. Terminada con solo nueve hoyos, una
sola fila. En foursomes (la pareja), sin puntos. En la fila del par, un punto por cada golpe
que recibe en ese hoyo, jugado o no (hueco, el que da un «plus»).
"""

from src.modules.share.application.textos_del_compartido import al_par, con_numero, texto
from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    HoyoDeLaTarjeta,
    TarjetaDelJugador,
)
from src.modules.share.infrastructure.imagen.base import (
    LIMA,
    TINTA_SOBRE_LIMA,
    Colores,
    ancho,
    t,
)
from src.modules.user.domain.value_objects.language import Language

_X, _ETIQUETA, _CELDA, _TOTAL = 420, 72, 60, 84
_CABEZA, _PAR, _GOLPES, _PUNTOS = 26, 26, 52, 24
_ANCHO_DE_LA_TABLA = _ETIQUETA + 9 * _CELDA + _TOTAL
_HOYOS_DE_IDA = 9
# Los puntos de los golpes recibidos: a la derecha de la celda, en la fila del par
_RADIO_DEL_PUNTO, _ENTRE_PUNTOS, _MARGEN_DEL_PUNTO = 3, 7, 8


def _simbolo(c: Colores, x: float, y: float, hoyo: HoyoDeLaTarjeta) -> str:
    """El símbolo del resultado: círculos bajo par (lima), cuadrados sobre par."""
    if hoyo.golpes is None:
        return ""
    diferencia = hoyo.golpes - hoyo.par
    cx, cy = x + _CELDA / 2, y + _GOLPES / 2
    trazo = f'fill="none" stroke="{c.tinta}" stroke-width="2"'
    if diferencia <= -2:  # noqa: PLR2004 - eagle o mejor
        return (
            f'<circle cx="{cx}" cy="{cy}" r="24" {trazo}/>'
            f'<circle cx="{cx}" cy="{cy}" r="18" fill="{LIMA}" stroke="{c.tinta}" stroke-width="2"/>'
        )
    if diferencia == -1:
        return f'<circle cx="{cx}" cy="{cy}" r="20" fill="{LIMA}" stroke="{c.tinta}" stroke-width="2"/>'
    if diferencia == 1:
        return f'<rect x="{cx - 20}" y="{cy - 20}" width="40" height="40" rx="6" {trazo}/>'
    if diferencia >= 2:  # noqa: PLR2004 - doble bogey o peor
        return (
            f'<rect x="{cx - 24}" y="{cy - 24}" width="48" height="48" rx="8" {trazo}/>'
            f'<rect x="{cx - 18}" y="{cy - 18}" width="36" height="36" rx="4" {trazo}/>'
        )
    return ""


def _recibidos(c: Colores, x: float, y: float, hoyo: HoyoDeLaTarjeta) -> str:
    """
    Un punto por golpe recibido en el hoyo, de derecha a izquierda; hueco, el que da un
    «plus». Nada si no recibe.
    """
    if not hoyo.recibidos:
        return ""
    if hoyo.recibidos > 0:
        pinta = f'fill="{c.tinta}"'
    else:
        pinta = f'fill="none" stroke="{c.tinta}" stroke-width="1.5"'
    cy = y + _CABEZA + _PAR / 2
    puntos = "".join(
        f'<circle cx="{x + _CELDA - _MARGEN_DEL_PUNTO - i * _ENTRE_PUNTOS}" cy="{cy}" '
        f'r="{_RADIO_DEL_PUNTO}" {pinta}/>'
        for i in range(abs(hoyo.recibidos))
    )
    return f'<g id="recibidos-{hoyo.numero}">{puntos}</g>'


def _nueve(
    c: Colores,
    hoyos: tuple[HoyoDeLaTarjeta, ...],
    y: float,
    nombre: str,
    con_puntos: bool,
    idioma: Language,
) -> str:
    """Una tabla de nueve hoyos: cabecera, par, golpes, puntos y el total de esos nueve."""
    alto = _CABEZA + _PAR + _GOLPES + (_PUNTOS if con_puntos else 0)
    jugados = [h for h in hoyos if h.jugado]
    partes = [
        f'<rect x="{_X}.5" y="{y + 0.5}" width="{_ANCHO_DE_LA_TABLA - 1}" height="{alto - 1}" '
        f'rx="10" fill="none" stroke="{c.linea}"/>',
        f'<rect x="{_X}" y="{y}" width="{_ANCHO_DE_LA_TABLA}" height="{_CABEZA}" fill="{c.cabeza}"/>',
        t(_X + 10, y + 18, texto(idioma, "hoyo").upper(), 12, 800, c.texto_cabeza, espaciado=1.2),
        t(_X + 10, y + _CABEZA + 18, texto(idioma, "par_corto").upper(), 12, 700, c.suave),
        t(_X + 10, y + _CABEZA + _PAR + 33, nombre.upper(), 16, 900, c.texto, espaciado=1),
    ]
    if con_puntos:
        partes.append(
            t(_X + 10, y + alto - 7, texto(idioma, "pts").upper(), 12, 700, c.suave, espaciado=1.2)
        )
    for i, hoyo in enumerate(hoyos):
        x = _X + _ETIQUETA + i * _CELDA
        medio = x + _CELDA / 2
        partes += [
            t(medio, y + 18, str(hoyo.numero), 15, 800, c.texto_cabeza, "middle"),
            t(medio, y + _CABEZA + 18, str(hoyo.par), 15, 700, c.suave, "middle"),
            _simbolo(c, x, y + _CABEZA + _PAR, hoyo),
            _recibidos(c, x, y, hoyo),
        ]
        if hoyo.jugado:
            golpes = "—" if hoyo.raya else str(hoyo.golpes)
            bajo_par = hoyo.golpes is not None and hoyo.golpes < hoyo.par
            color = TINTA_SOBRE_LIMA if bajo_par else c.texto
            partes.append(t(medio, y + _CABEZA + _PAR + 34, golpes, 24, 800, color, "middle"))
            if con_puntos and hoyo.puntos is not None:
                partes.append(t(medio, y + alto - 7, str(hoyo.puntos), 14, 800, c.texto, "middle"))
    total_x = _X + _ETIQUETA + 9 * _CELDA + _TOTAL / 2
    partes += [
        t(total_x, y + 18, nombre.upper(), 12, 800, c.texto_cabeza, "middle", 1.2),
        t(total_x, y + _CABEZA + 18, str(sum(h.par for h in hoyos)), 15, 700, c.suave, "middle"),
    ]
    if jugados:
        bruto = sum(h.bruto or 0 for h in jugados)
        partes.append(t(total_x, y + _CABEZA + _PAR + 36, str(bruto), 28, 900, c.texto, "middle"))
        if con_puntos:
            partes += [
                f'<rect x="{total_x - _TOTAL / 2}" y="{y + alto - _PUNTOS}" width="{_TOTAL}" '
                f'height="{_PUNTOS}" fill="{LIMA}"/>',
                t(
                    total_x,
                    y + alto - 7,
                    str(sum(h.puntos or 0 for h in jugados)),
                    15,
                    900,
                    TINTA_SOBRE_LIMA,
                    "middle",
                ),
            ]
    for i in range(10):
        x = _X + _ETIQUETA + i * _CELDA
        partes.append(f'<rect x="{x - 1}" y="{y}" width="1" height="{alto}" fill="{c.linea}"/>')
    for fila_y in (y + _CABEZA + _PAR, *((y + alto - _PUNTOS,) if con_puntos else ())):
        partes.append(
            f'<rect x="{_X}" y="{fila_y}" width="{_ANCHO_DE_LA_TABLA}" height="1" fill="{c.linea}"/>'
        )
    return "".join(partes)


def _leyenda(c: Colores, y: float, idioma: Language) -> str:
    """Eagle, birdie, bogey y doble bogey, con su símbolo."""
    partes: list[str] = []
    x: float = _X
    for clave, diferencia in (("eagle", -2), ("birdie", -1), ("bogey", 1), ("doble_bogey", 2)):
        muestra = HoyoDeLaTarjeta(0, 4, 4 + diferencia, False, 0, None)
        partes.append(
            f'<g transform="translate({x} {y - 14}) scale(0.4)">{_simbolo(c, 0, 0, muestra)}</g>'
        )
        nombre = texto(idioma, clave)
        partes.append(t(x + 30, y, nombre, 15, 700, c.suave))
        x += 30 + ancho(nombre, 700, 15) + 28
    return "".join(partes)


def _golpes_recibidos(tarjeta_: TarjetaDelJugador, idioma: Language) -> str:
    """
    «Recibe 3 golpes · neto 75», «Sin golpes · neto 78» o «Devuelve 2 golpes» (un «plus»):
    los de esa partida en todas las modalidades, no el HCP de juego, que en match play (el
    reparto va sobre la diferencia) y en foursomes (los de la pareja) confundía (B11).
    """
    recibidos = tarjeta_.golpes_recibidos
    if recibidos == 0:
        return texto(idioma, "sin_golpes_neto", neto=tarjeta_.neto)
    clave = "recibe_neto" if recibidos > 0 else "devuelve_neto"
    return con_numero(idioma, clave, abs(recibidos), n=abs(recibidos), neto=tarjeta_.neto)


def tarjeta(
    c: Colores, tarjeta_: TarjetaDelJugador, estado: EstadoDelJuego, idioma: Language
) -> str:
    """El cuerpo de la imagen de una tarjeta."""
    ida = tarjeta_.hoyos[:_HOYOS_DE_IDA]
    vuelta = tarjeta_.hoyos[_HOYOS_DE_IDA:]
    terminada = estado is EstadoDelJuego.FINAL
    # Terminada con solo una de las dos mitades, una sola fila
    filas = [
        (nueve, texto(idioma, clave))
        for nueve, clave, con in (
            (ida, "ida", tarjeta_.con_ida),
            (vuelta, "vuelta", tarjeta_.con_vuelta),
        )
        if con or not terminada
    ] or [(ida, texto(idioma, "ida"))]
    alto = _CABEZA + _PAR + _GOLPES + (_PUNTOS if tarjeta_.con_puntos else 0)
    y = 220 if len(filas) == 2 else 270  # noqa: PLR2004 - dos filas, ida y vuelta
    partes = []
    for i, (nueve, nombre) in enumerate(filas):
        partes.append(_nueve(c, nueve, y + i * (alto + 12), nombre, tarjeta_.con_puntos, idioma))
    partes.append(_leyenda(c, 524 if tarjeta_.con_puntos else 500, idioma))
    # A la izquierda: el bruto, el neto respecto al par y los puntos
    neto = al_par(tarjeta_.neto_al_par, idioma)
    partes += [
        t(56, 392, str(tarjeta_.bruto), 200, 900, c.texto, espaciado=-10),
        t(
            64,
            428,
            con_numero(idioma, "golpes", tarjeta_.bruto).upper(),
            22,
            800,
            c.texto,
            espaciado=1.8,
        ),
    ]
    x: float = 64
    chip_neto = texto(idioma, "neto_chip", valor=neto)
    ancho_neto = ancho(chip_neto, 900, 26) + 20
    partes += [
        f'<rect x="{x}" y="446" width="{ancho_neto:.1f}" height="38" rx="6" fill="{LIMA}"/>',
        t(x + 10, 474, chip_neto, 26, 900, TINTA_SOBRE_LIMA),
    ]
    if tarjeta_.puntos is not None:
        x += ancho_neto + 8
        chip_puntos = con_numero(idioma, "puntos_chip", tarjeta_.puntos, valor=tarjeta_.puntos)
        ancho_puntos = ancho(chip_puntos, 900, 26) + 20
        partes += [
            f'<rect x="{x + 0.75}" y="446.75" width="{ancho_puntos - 1.5:.1f}" height="36.5" rx="6" '
            f'fill="none" stroke="{c.tinta}" stroke-width="1.5"/>',
            t(x + 10, 474, chip_puntos, 26, 900, c.texto),
        ]
    detalle = _golpes_recibidos(tarjeta_, idioma)
    if not terminada and 0 < tarjeta_.jugados < len(tarjeta_.hoyos):
        # El número del último hoyo jugado (empezada en el 10, «tras el 13»), no cuántos lleva
        detalle = f"{texto(idioma, 'tras', n=tarjeta_.ultimo_jugado)} · {detalle}"
    partes.append(t(64, 512, detalle, 15, 700, c.suave))
    return "".join(partes)
