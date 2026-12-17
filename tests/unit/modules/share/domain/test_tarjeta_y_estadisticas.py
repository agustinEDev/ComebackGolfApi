"""
La tarjeta de un jugador y las estadísticas del perfil en la instantánea (ADR-068, API-2).

| Caso | Situación                                            | Resultado                           |
|------|------------------------------------------------------|-------------------------------------|
| A24  | Tipo y alcance que no van juntos, o sin destino      | No es una petición válida           |
| B13  | Tarjeta: bruto, neto respecto al par, puntos         | Sumas de lo jugado                  |
| B16  | Hoyo con raya                                        | Doble bogey neto en el bruto, 0 pts |
| B18  | Tarjeta en juego                                     | Hoyos jugados                       |
| B17  | Nueve hoyos                                          | Solo esos jugados                   |
| B19  | Foursomes: la tarjeta de la pareja, sin puntos       | Dos nombres, sin total de puntos    |
| G2   | Uno de la tarjeta borra su cuenta                    | «Jugador» en su nombre              |
"""

from datetime import date, datetime
from uuid import uuid4

import pytest

from src.modules.share.domain.entities.share import Share
from src.modules.share.domain.value_objects.instantanea import (
    EstadisticasDelPerfil,
    EstadoDelJuego,
    HoyoDeLaTarjeta,
    Instantanea,
    TarjetaDelJugador,
)
from src.modules.share.domain.value_objects.share_kind import (
    ShareKind,
    ShareScope,
    Theme,
    peticion_valida,
)
from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.user_id import UserId

K, S = ShareKind, ShareScope
DESTINO, SUJETO = uuid4(), uuid4()


@pytest.mark.parametrize(
    ("kind", "scope", "target", "subject", "valida"),
    [
        (K.STANDINGS, S.OVERALL, DESTINO, None, True),
        (K.STANDINGS, S.QUICK_MATCH, DESTINO, None, True),
        (K.STANDINGS, S.STROKE_GROUP, DESTINO, None, False),
        (K.STANDINGS, S.OVERALL, DESTINO, SUJETO, False),
        (K.STANDINGS, S.OVERALL, None, None, False),
        (K.SCORECARD, S.RYDER_MATCH, DESTINO, SUJETO, True),
        (K.SCORECARD, S.STROKE_GROUP, DESTINO, SUJETO, True),
        (K.SCORECARD, S.QUICK_MATCH, DESTINO, SUJETO, True),
        (K.SCORECARD, S.QUICK_MATCH, DESTINO, None, False),
        (K.SCORECARD, S.OVERALL, DESTINO, SUJETO, False),
        (K.STATS, S.PROFILE, None, None, True),
        (K.STATS, S.PROFILE, DESTINO, None, False),
        (K.STATS, S.OVERALL, None, None, False),
    ],
)
def test_a24_only_the_approved_kind_and_scope_pairs_are_valid(kind, scope, target, subject, valida):
    """
    Given: un tipo, un alcance, y si llevan destino y jugador
    Then: solo valen clasificación (con destino), tarjeta (con destino y jugador) y
        estadísticas (sin nada: son las de quien comparte)
    """
    assert peticion_valida(kind, scope, target, subject) is valida


def _hoyos(golpes: list[int | None], raya: set[int] = frozenset(), recibidos: int = 1):
    hoyos = []
    for n, g in enumerate(golpes, start=1):
        jugado = g is not None or n in raya
        hoyos.append(
            HoyoDeLaTarjeta(
                numero=n,
                par=4,
                golpes=g,
                raya=n in raya,
                recibidos=recibidos,
                puntos=(0 if n in raya else max(0, 2 + 4 - (g - recibidos))) if jugado else None,
            )
        )
    return tuple(hoyos)


def test_b13_totals_of_a_full_card():
    """
    Given: 18 hoyos de par 4 a 5 golpes, recibiendo uno en cada uno
    Then: bruto 90, neto respecto al par 0 (90 - 18 - 72), 36 puntos, 18 jugados
    """
    tarjeta = TarjetaDelJugador(("Ana",), 18, True, _hoyos([5] * 18))

    assert (tarjeta.bruto, tarjeta.neto, tarjeta.neto_al_par) == (90, 72, 0)
    assert (tarjeta.puntos, tarjeta.jugados) == (36, 18)


def test_b16_a_pickup_counts_as_net_double_bogey_and_zero_points():
    """
    Given: un hoyo con raya (par 4, recibe 1) y otro a 4
    Then: la raya suma 7 de bruto (par + 2 + 1) y 0 puntos; neto respecto al par +2 en ella
    """
    tarjeta = TarjetaDelJugador(("Ana",), 1, True, _hoyos([None, 4], raya={1}))

    assert (tarjeta.bruto, tarjeta.puntos, tarjeta.jugados) == (11, 3, 2)
    assert tarjeta.neto_al_par == 2 + (-1)


def test_b17_b18_holes_played_and_nines():
    """
    Given: solo los nueve primeros jugados, y luego una a medias (12 de 18)
    Then: cuenta los jugados, y sabe qué nueves tienen hoyos
    """
    nueve = TarjetaDelJugador(("Ana",), 0, True, _hoyos([4] * 9 + [None] * 9))
    a_medias = TarjetaDelJugador(("Ana",), 0, True, _hoyos([4] * 12 + [None] * 6))

    assert (nueve.jugados, nueve.con_ida, nueve.con_vuelta) == (9, True, False)
    assert (a_medias.jugados, a_medias.con_ida, a_medias.con_vuelta) == (12, True, True)


def test_b19_foursomes_card_has_the_pair_and_no_points():
    """
    Given: la tarjeta de la pareja de un foursomes
    Then: lleva los dos nombres y no suma puntos (no es vuelta propia)
    """
    tarjeta = TarjetaDelJugador(("Ana", "Luis"), 9, False, _hoyos([5] * 18))

    assert tarjeta.nombre == "Ana / Luis"
    assert tarjeta.puntos is None


def _compartido(contenido, player_ids) -> Share:
    return Share.crear(
        huella="a" * 64,
        kind=ShareKind.SCORECARD,
        scope=ShareScope.QUICK_MATCH,
        target_id=DESTINO,
        shared_by=UserId.generate(),
        theme=Theme.LIGHT,
        idioma=Language.ES,
        zona="Europe/Madrid",
        instantanea=Instantanea(
            "La Reserva",
            "La Reserva · Par 72",
            date(2026, 12, 13),
            EstadoDelJuego.FINAL,
            datetime(2026, 12, 13),
            "Agustín",
            contenido,
        ),
        player_ids=player_ids,
        ahora=datetime(2026, 12, 13),
    )


def test_g2_anonymize_a_card_replaces_that_name_only():
    """
    Given: la tarjeta de la pareja (Ana y Luis)
    When: Luis borra su cuenta
    Then: «Ana / Jugador»; su cuenta sale de `player_ids`
    """
    ana, luis = UserId.generate(), UserId.generate()
    compartido = _compartido(
        TarjetaDelJugador(("Ana", "Luis"), 9, False, _hoyos([5] * 18)), (ana, luis)
    )

    compartido.anonimiza(luis, "Jugador")

    assert compartido.instantanea.contenido.nombre == "Ana / Jugador"
    assert compartido.player_ids == (ana, None)


def test_g2_stats_snapshot_has_no_one_to_anonymize():
    """
    Given: unas estadísticas compartidas (las de quien comparte, que al borrarse se borran)
    When: se anonimiza a alguien
    Then: nada cambia
    """
    estadisticas = EstadisticasDelPerfil(14.2, -1.3, 76, 23, 41)
    compartido = _compartido(estadisticas, ())

    compartido.anonimiza(UserId.generate(), "Jugador")

    assert compartido.instantanea.contenido == estadisticas


def test_b17_the_ninth_hole_belongs_to_the_front_nine():
    """
    Given: una tarjeta con solo el 9 jugado, y otra con solo el 10
    Then: la primera tiene ida y no vuelta; la segunda, al revés
    """
    solo_el_nueve = TarjetaDelJugador(("Ana",), 0, True, _hoyos([None] * 8 + [4] + [None] * 9))
    solo_el_diez = TarjetaDelJugador(("Ana",), 0, True, _hoyos([None] * 9 + [4] + [None] * 8))

    assert (solo_el_nueve.con_ida, solo_el_nueve.con_vuelta) == (True, False)
    assert (solo_el_diez.con_ida, solo_el_diez.con_vuelta) == (False, True)


@pytest.mark.parametrize(
    ("golpes", "raya", "puntos"),
    [(5, False, 2), (3, False, 4), (9, False, 0), (None, True, 0), (None, False, None)],
)
def test_b13_b16_hole_factory_computes_its_stableford_points(golpes, raya, puntos):
    """
    Given: un par 4 en el que recibe un golpe
    When: se crea el hoyo con 5, 3, 9, raya o sin jugar
    Then: 2, 4, 0, 0 (la raya) y None (sin jugar) puntos
    """
    assert HoyoDeLaTarjeta.de(1, 4, golpes, raya, 1).puntos == puntos


def test_b18_last_hole_played_is_its_number_not_the_count():
    """
    Given: una tarjeta empezada en el 10 que lleva del 10 al 13 (cuatro hoyos)
    Then: el último jugado es el 13, y el par, el de lo que hay en la tarjeta
    """
    tarjeta = TarjetaDelJugador(("Ana",), 0, True, _hoyos([None] * 9 + [4] * 4 + [None] * 5))

    assert (tarjeta.jugados, tarjeta.ultimo_jugado) == (4, 13)
    assert tarjeta.par == 72
