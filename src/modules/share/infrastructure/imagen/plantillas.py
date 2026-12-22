"""
Las plantillas SVG de las imágenes compartidas (ADR-069), las del canvas «Sistema elegido»:
el papel con troquel y muescas (claro sobre Deep Forest, oscuro sobre Sand), el wordmark
original arriba, Gabarito y cifras enormes. 1200 x 630, lo que pinta WhatsApp. Aquí, las
clasificaciones y el reparto; la tarjeta y las estadísticas tienen la suya.
"""

from src.modules.share.application.textos_del_compartido import (
    al_par,
    con_numero,
    etiqueta,
    formato,
    puntos,
    texto,
)
from src.modules.share.domain.value_objects.instantanea import (
    EstadisticasDelPerfil,
    EstadoDelJuego,
    FilaDeLaTabla,
    Instantanea,
    MarcadorRyder,
    ModoDeLaTabla,
    PartidoRyder,
    TablaDeStrokePlay,
    TarjetaDelJugador,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.share.infrastructure.imagen.base import (
    ALTO,
    ANCHO,
    COLORES,
    DIRECTORIO_DE_FUENTES,
    FAMILIA,
    FUERA_DE_XML,
    LIMA,
    TINTA_SOBRE_LIMA,
    Colores,
    ancho,
    papel,
    recorta,
    t,
)
from src.modules.share.infrastructure.imagen.plantilla_de_la_tarjeta import tarjeta
from src.modules.share.infrastructure.imagen.plantilla_de_las_estadisticas import estadisticas
from src.modules.user.domain.value_objects.language import Language

__all__ = ["DIRECTORIO_DE_FUENTES", "FAMILIA", "ancho", "recorta", "svg_de"]

# «11th» a «20th» van con «th» aunque acaben en 1, 2 o 3
_ONCE_A_VEINTE = (10, 20)
# Un resultado de más letras («3 UP») va algo más pequeño que «2&1»
_LARGO_CORTO = 3
# La columna del nombre en la tabla: con aire tras «Puesto» (y «T13»)
_X_DEL_NOMBRE = 704
# Lo que le quita al nombre la columna del hándicap de juego
_ANCHO_DEL_HCP = 60


def _marcador(c: Colores, m: MarcadorRyder) -> str:
    """Los dos equipos con sus puntos enormes y la barra de lo repartido."""
    total = m.puntos_a + m.puntos_b
    lleno_a = 1072 * m.puntos_a / total if total else 0
    lleno_b = 1072 * m.puntos_b / total if total else 0
    return "".join(
        [
            f'<rect x="64" y="232" width="18" height="18" rx="4" fill="{c.equipo_a}"/>',
            t(94, 249, recorta(m.equipo_a, 800, 28, 470), 28, 800, c.texto),
            t(56, 430, puntos(m.puntos_a), 220, 900, c.texto, espaciado=-11),
            f'<rect x="600" y="232" width="1" height="210" fill="{c.linea}"/>',
            f'<rect x="640" y="232" width="18" height="18" rx="4" fill="{c.equipo_b}"/>',
            t(670, 249, recorta(m.equipo_b, 800, 28, 466), 28, 800, c.texto),
            t(632, 430, puntos(m.puntos_b), 220, 900, c.texto, espaciado=-11),
            f'<rect x="64.5" y="474.5" width="1071" height="11" rx="5.5" fill="none" '
            f'stroke="{c.linea}"/>',
            f'<rect x="64" y="474" width="{lleno_a:.1f}" height="12" rx="6" fill="{c.equipo_a}"/>',
            f'<rect x="{1136 - lleno_b:.1f}" y="474" width="{lleno_b:.1f}" height="12" rx="6" '
            f'fill="{c.equipo_b}"/>',
            f'<rect x="599" y="467" width="2" height="26" fill="{c.tinta}"/>',
        ]
    )


def _ordinal(puesto: int, idioma: Language) -> str:
    if idioma is Language.EN:
        sufijo = (
            "th"
            if _ONCE_A_VEINTE[0] <= puesto % 100 <= _ONCE_A_VEINTE[1]
            else {1: "st", 2: "nd", 3: "rd"}.get(puesto % 10, "th")
        )
        return f"{puesto}{sufijo}"
    return f"{puesto}.º"


def _valor(fila: FilaDeLaTabla, tipo: TipoDeTabla, idioma: Language) -> str:
    """Stableford, los puntos; Medal, el neto respecto al par, por lo que se ordena."""
    if tipo is TipoDeTabla.STABLEFORD:
        return "—" if fila.valor is None else str(fila.valor)
    return al_par(fila.valor, idioma)


def _destacado(c: Colores, tabla: TablaDeStrokePlay, idioma: Language) -> str:
    """El bloque de la izquierda: tu puesto (ventana) o quien va primero (podio)."""
    suya = next((f for f in tabla.filas if f.resaltada), None)
    stableford = tabla.tipo is TipoDeTabla.STABLEFORD
    if tabla.modo is ModoDeLaTabla.WINDOW and suya is not None and suya.puesto is not None:
        if stableford:
            unidad = con_numero(idioma, "puntos_stableford", suya.valor)
            detalle = f"{_valor(suya, tabla.tipo, idioma)} {unidad}"
        else:
            detalle = con_numero(
                idioma,
                "golpes_neto",
                suya.golpes_brutos,
                bruto=suya.golpes_brutos or "—",
                neto=_valor(suya, tabla.tipo, idioma),
            )
        de = texto(idioma, "de", n=tabla.jugadores)
        return "".join(
            [
                t(56, 410, _ordinal(suya.puesto, idioma), 200, 900, c.texto, espaciado=-10),
                t(64, 456, recorta(f"{de} · {suya.nombre}", 800, 26, 500), 26, 800, c.texto),
                t(64, 488, detalle, 20, 700, c.suave),
            ]
        )
    primero = tabla.filas[0] if tabla.filas else None
    if primero is None:
        return ""
    unidad = (
        con_numero(idioma, "puntos_stableford", primero.valor)
        if stableford
        else f"{texto(idioma, 'neto')} · {primero.golpes_brutos or '—'} "
        f"{con_numero(idioma, 'golpes', primero.golpes_brutos)}"
    )
    return "".join(
        [
            t(64, 252, texto(idioma, "gana").upper(), 15, 800, c.suave, espaciado=1.5),
            t(64, 318, recorta(primero.nombre, 900, 56, 500), 56, 900, c.texto, espaciado=-1.1),
            t(56, 470, _valor(primero, tabla.tipo, idioma), 160, 900, c.texto, espaciado=-8),
            t(64, 508, unidad.upper(), 20, 800, c.texto, espaciado=1.6),
        ]
    )


def _tabla(c: Colores, tabla: TablaDeStrokePlay, idioma: Language) -> str:
    """Las cinco filas de la derecha, con la tuya en lima."""
    stableford = tabla.tipo is TipoDeTabla.STABLEFORD
    cabecera = [
        t(616, 245, texto(idioma, "puesto").upper(), 14, 700, c.suave, espaciado=1.4),
        t(_X_DEL_NOMBRE, 245, texto(idioma, "jugador").upper(), 14, 700, c.suave, espaciado=1.4),
    ]
    if stableford:
        cabecera.append(t(1120, 245, texto(idioma, "puntos").upper(), 14, 700, c.suave, "end", 1.4))
    else:
        cabecera.append(t(1020, 245, texto(idioma, "golpes").upper(), 14, 700, c.suave, "end", 1.4))
        cabecera.append(t(1120, 245, texto(idioma, "neto").upper(), 14, 700, c.suave, "end", 1.4))
    # La clasificación de una partida rápida enseña el hándicap de juego de cada uno
    con_hcp = any(f.hcp is not None for f in tabla.filas)
    x_del_hcp = 1020 if stableford else 910
    if con_hcp:
        cabecera.append(t(x_del_hcp, 245, "HCP", 14, 700, c.suave, "end", 1.4))
    filas = []
    ancho_del_nombre = (284 if stableford else 204) - (_ANCHO_DEL_HCP if con_hcp else 0)
    for i, fila in enumerate(tabla.filas):
        arriba = 256 + i * 52
        base = arriba + 35
        color = TINTA_SOBRE_LIMA if fila.resaltada else c.texto
        if fila.resaltada:
            filas.append(
                f'<rect x="600.75" y="{arriba + 0.75}" width="534.5" height="50.5" rx="8" '
                f'fill="{LIMA}" stroke="{c.tinta}" stroke-width="1.5"/>'
            )
        else:
            filas.append(
                f'<rect x="600" y="{arriba + 51}" width="536" height="1" fill="{c.linea}"/>'
            )
        puesto = "—" if fila.puesto is None else f"{'T' if fila.empatado else ''}{fila.puesto}"
        if con_hcp:
            hcp = "—" if fila.hcp is None else str(fila.hcp)
            filas.append(
                t(x_del_hcp, base, hcp, 20, 700, color if fila.resaltada else c.suave, "end")
            )
        filas.append(
            t(
                616,
                base,
                puesto,
                24,
                900 if fila.resaltada else 700,
                color if fila.resaltada else c.suave,
            )
        )
        # En juego, los hoyos que lleva, pequeño tras el nombre (que se corta para dejarle sitio)
        tras = texto(idioma, "tras", n=fila.tras) if fila.tras else ""
        ancho_del_tras = ancho(tras, 700, 14) + 10 if tras else 0
        peso = 800 if fila.resaltada else 700
        nombre = recorta(
            FUERA_DE_XML.sub("", fila.nombre), peso, 24, ancho_del_nombre - ancho_del_tras
        )
        filas.append(t(_X_DEL_NOMBRE, base, nombre, 24, peso, color))
        if tras:
            filas.append(
                t(
                    _X_DEL_NOMBRE + ancho(nombre, peso, 24) + 10,
                    base - 2,
                    tras,
                    14,
                    700,
                    color if fila.resaltada else c.suave,
                )
            )
        if stableford:
            filas.append(
                t(
                    1120,
                    base,
                    f"{_valor(fila, tabla.tipo, idioma)} {texto(idioma, 'pts')}",
                    26,
                    900,
                    color,
                    "end",
                )
            )
        else:
            bruto = "—" if fila.golpes_brutos is None else str(fila.golpes_brutos)
            filas.append(t(1020, base, bruto, 22, 700, color, "end"))
            filas.append(t(1120, base, _valor(fila, tabla.tipo, idioma), 26, 900, color, "end"))
    return "".join(cabecera + filas)


def _partido(c: Colores, p: PartidoRyder, estado: EstadoDelJuego, idioma: Language) -> str:
    """Los jugadores de cada lado y el resultado enorme en medio."""
    final = estado is EstadoDelJuego.FINAL
    # Sin resultado no se comparte (NO_RESULT): nunca un «AS» inventado
    resultado = p.resultado or "—"
    if resultado.endswith("UP"):
        resultado = f"{resultado[:-2]} UP"
    if final:
        debajo = texto(idioma, "empate") if p.ganador == "HALVED" else texto(idioma, "FINAL")
    else:
        debajo = texto(idioma, "tras", n=p.hoyos) if p.hoyos else texto(idioma, "por_jugar")
    # Una partida rápida no tiene nombres de equipo: sin ellos, solo los jugadores
    equipos = (
        [
            f'<rect x="64" y="236" width="16" height="16" rx="4" fill="{c.equipo_a}"/>',
            t(90, 250, recorta(p.equipo_a.upper(), 800, 15, 300), 15, 800, c.suave, espaciado=1.5),
            f'<rect x="1120" y="236" width="16" height="16" rx="4" fill="{c.equipo_b}"/>',
            t(1110, 250, recorta(p.equipo_b.upper(), 800, 15, 300), 15, 800, c.suave, "end", 1.5),
        ]
        if p.equipo_a or p.equipo_b
        else []
    )
    partes = [
        *equipos,
        t(600, 250, formato(idioma, p.formato).upper(), 15, 800, c.suave, "middle", 1.5),
        t(
            600,
            400,
            resultado,
            150 if len(resultado) > _LARGO_CORTO else 170,
            900,
            c.texto,
            "middle",
            -7,
        ),
        t(600, 440, debajo, 18, 700, c.suave, "middle"),
    ]
    for i, nombre in enumerate(p.jugadores_a[:2]):
        peso = 900 if p.ganador == "A" else 700
        partes.append(t(64, 300 + i * 46, recorta(nombre, peso, 40, 340), 40, peso, c.texto))
    for i, nombre in enumerate(p.jugadores_b[:2]):
        peso = 900 if p.ganador == "B" else 700
        partes.append(
            t(1136, 300 + i * 46, recorta(nombre, peso, 40, 340), 40, peso, c.texto, "end")
        )
    if final and p.ganador in ("A", "B"):
        ganan = texto(idioma, "ganan").upper()
        ancho_ = ancho(ganan, 900, 18, 1.08) + 24
        y = 300 + 46 * max(len(p.jugadores_a[:2]), len(p.jugadores_b[:2])) - 18
        x = 64 if p.ganador == "A" else 1136 - ancho_
        partes.append(
            f'<rect x="{x:.1f}" y="{y}" width="{ancho_:.1f}" height="32" rx="6" fill="{LIMA}"/>'
        )
        partes.append(t(x + 12, y + 23, ganan, 18, 900, TINTA_SOBRE_LIMA, espaciado=1.08))
    return "".join(partes)


def svg_de(
    instantanea: Instantanea,
    kind: ShareKind,
    scope: ShareScope,
    tema: Theme,
    idioma: Language,
    zona: str,
) -> str:
    """El SVG entero de una instantánea, con su tema y su idioma."""
    c = COLORES[tema]
    contenido = instantanea.contenido
    titulo = subtitulo = None
    if isinstance(contenido, TarjetaDelJugador):
        # El título de la tarjeta es el jugador (o la pareja), de la instantánea anonimizable
        cuerpo, titulo = tarjeta(c, contenido, instantanea.estado, idioma), contenido.nombre
    elif isinstance(contenido, EstadisticasDelPerfil):
        cuerpo, subtitulo = estadisticas(c, contenido, idioma), texto(idioma, "perfil")
    elif isinstance(contenido, MarcadorRyder):
        cuerpo = _marcador(c, contenido)
    elif isinstance(contenido, PartidoRyder):
        cuerpo = _partido(c, contenido, instantanea.estado, idioma)
    else:
        cuerpo = _destacado(c, contenido, idioma) + _tabla(c, contenido, idioma)
    cabecera = papel(
        c, instantanea, idioma, zona, etiqueta(kind, scope, idioma, contenido), titulo, subtitulo
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{ANCHO}" height="{ALTO}" '
        f'viewBox="0 0 {ANCHO} {ALTO}" font-family="{FAMILIA}">{cabecera}{cuerpo}</svg>'
    )
