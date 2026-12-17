"""
La instantánea de un compartido en JSON, con su versión (ADR-068).

Lo de dentro es solo lo que sale en la imagen; aquí se traduce a diccionarios y vuelta.
Una versión que este código no conoce no se lee a ciegas: falla.
"""

import json
from datetime import date, datetime
from typing import Any

from src.modules.share.domain.value_objects.instantanea import (
    VERSION_DE_LA_INSTANTANEA,
    Contenido,
    EstadisticasDelPerfil,
    EstadoDelJuego,
    FilaDeLaTabla,
    HoyoDeLaTarjeta,
    Instantanea,
    InstantaneaInvalidaError,
    MarcadorRyder,
    ModoDeLaTabla,
    PartidoRyder,
    TablaDeStrokePlay,
    TarjetaDelJugador,
    TipoDeTabla,
)

# Lo que puede ocupar una (también lo vigila una restricción de la tabla)
TAMANO_MAXIMO = 8 * 1024

_MARCADOR, _PARTIDO, _TABLA = "RYDER_SCORE", "RYDER_MATCH", "STROKE_TABLE"
_TARJETA, _ESTADISTICAS = "SCORECARD", "STATS"


def en_json(instantanea: Instantanea) -> dict[str, Any]:
    """
    Raises:
        InstantaneaInvalidaError: Si pasa del tamaño máximo
    """
    datos = {
        "version": VERSION_DE_LA_INSTANTANEA,
        "titulo": instantanea.titulo,
        "subtitulo": instantanea.subtitulo,
        "dia": instantanea.dia.isoformat() if instantanea.dia else None,
        "estado": instantanea.estado.value,
        "momento": instantanea.momento.isoformat(),
        "quien_comparte": instantanea.quien_comparte,
        "contenido": _contenido_en_json(instantanea.contenido),
    }
    if len(json.dumps(datos, ensure_ascii=False).encode()) > TAMANO_MAXIMO:
        raise InstantaneaInvalidaError("The snapshot is too big.")
    return datos


def de_json(datos: dict[str, Any]) -> Instantanea:
    """
    Raises:
        InstantaneaInvalidaError: Si su versión no es una que se sepa leer
    """
    if datos.get("version") != VERSION_DE_LA_INSTANTANEA:
        raise InstantaneaInvalidaError("Unknown snapshot version.")
    return Instantanea(
        titulo=datos["titulo"],
        subtitulo=datos["subtitulo"],
        dia=date.fromisoformat(datos["dia"]) if datos["dia"] else None,
        estado=EstadoDelJuego(datos["estado"]),
        momento=datetime.fromisoformat(datos["momento"]),
        quien_comparte=datos["quien_comparte"],
        contenido=_contenido_de_json(datos["contenido"]),
    )


def _contenido_en_json(contenido: Contenido) -> dict[str, Any]:
    if isinstance(contenido, TarjetaDelJugador):
        return {
            "clase": _TARJETA,
            "nombres": list(contenido.nombres),
            "hcp_de_juego": contenido.hcp_de_juego,
            "con_puntos": contenido.con_puntos,
            # Cada hoyo por sus claves, no por su posición: un campo nuevo no descoloca nada
            "hoyos": [
                {
                    "numero": h.numero,
                    "par": h.par,
                    "golpes": h.golpes,
                    "raya": h.raya,
                    "recibidos": h.recibidos,
                    "puntos": h.puntos,
                }
                for h in contenido.hoyos
            ],
        }
    if isinstance(contenido, EstadisticasDelPerfil):
        return {
            "clase": _ESTADISTICAS,
            "handicap": contenido.handicap,
            "tendencia": contenido.tendencia,
            "mejor_vuelta": contenido.mejor_vuelta,
            "birdies": contenido.birdies,
            "vueltas": contenido.vueltas,
            "vueltas_con_tope": contenido.vueltas_con_tope,
        }
    if isinstance(contenido, MarcadorRyder):
        return {
            "clase": _MARCADOR,
            "equipo_a": contenido.equipo_a,
            "equipo_b": contenido.equipo_b,
            "puntos_a": contenido.puntos_a,
            "puntos_b": contenido.puntos_b,
        }
    if isinstance(contenido, PartidoRyder):
        return {
            "clase": _PARTIDO,
            "formato": contenido.formato,
            "equipo_a": contenido.equipo_a,
            "equipo_b": contenido.equipo_b,
            "jugadores_a": list(contenido.jugadores_a),
            "jugadores_b": list(contenido.jugadores_b),
            "resultado": contenido.resultado,
            "ganador": contenido.ganador,
            "hoyos": contenido.hoyos,
        }
    return {
        "clase": _TABLA,
        "tipo": contenido.tipo.value,
        "jugadores": contenido.jugadores,
        "modo": contenido.modo.value,
        "filas": [
            {
                "puesto": f.puesto,
                "empatado": f.empatado,
                "nombre": f.nombre,
                "valor": f.valor,
                "golpes_brutos": f.golpes_brutos,
                "golpes_netos": f.golpes_netos,
                "resaltada": f.resaltada,
                "tras": f.tras,
                "hcp": f.hcp,
            }
            for f in contenido.filas
        ],
    }


def _contenido_de_json(datos: dict[str, Any]) -> Contenido:
    clase = datos["clase"]
    if clase == _MARCADOR:
        return MarcadorRyder(
            datos["equipo_a"], datos["equipo_b"], datos["puntos_a"], datos["puntos_b"]
        )
    if clase == _PARTIDO:
        return PartidoRyder(
            formato=datos["formato"],
            equipo_a=datos["equipo_a"],
            equipo_b=datos["equipo_b"],
            jugadores_a=tuple(datos["jugadores_a"]),
            jugadores_b=tuple(datos["jugadores_b"]),
            resultado=datos["resultado"],
            ganador=datos["ganador"],
            hoyos=datos["hoyos"],
        )
    if clase == _TABLA:
        return TablaDeStrokePlay(
            tipo=TipoDeTabla(datos["tipo"]),
            jugadores=datos["jugadores"],
            modo=ModoDeLaTabla(datos["modo"]),
            filas=tuple(
                FilaDeLaTabla(
                    puesto=f["puesto"],
                    empatado=f["empatado"],
                    nombre=f["nombre"],
                    valor=f["valor"],
                    golpes_brutos=f["golpes_brutos"],
                    golpes_netos=f["golpes_netos"],
                    resaltada=f["resaltada"],
                    # Las guardadas antes de que existiera, sin él
                    tras=f.get("tras"),
                    hcp=f.get("hcp"),
                )
                for f in datos["filas"]
            ),
        )
    if clase == _TARJETA:
        return TarjetaDelJugador(
            nombres=tuple(datos["nombres"]),
            hcp_de_juego=datos["hcp_de_juego"],
            con_puntos=datos["con_puntos"],
            hoyos=tuple(
                HoyoDeLaTarjeta(
                    numero=h["numero"],
                    par=h["par"],
                    golpes=h["golpes"],
                    raya=h["raya"],
                    recibidos=h["recibidos"],
                    puntos=h["puntos"],
                )
                for h in datos["hoyos"]
            ),
        )
    if clase == _ESTADISTICAS:
        return EstadisticasDelPerfil(
            handicap=datos["handicap"],
            tendencia=datos["tendencia"],
            mejor_vuelta=datos["mejor_vuelta"],
            birdies=datos["birdies"],
            vueltas=datos["vueltas"],
            vueltas_con_tope=bool(datos.get("vueltas_con_tope", False)),
        )
    raise InstantaneaInvalidaError("Unknown snapshot content.")
