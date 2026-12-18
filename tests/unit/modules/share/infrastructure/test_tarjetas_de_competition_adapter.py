"""
La tarjeta de un jugador de un torneo, con los casos de uso de competition (ADR-069, API-2).

| Caso | Situación                                            | Resultado                           |
|------|------------------------------------------------------|-------------------------------------|
| A17  | Ryder: un jugador que se ve, partido terminado       | Su tarjeta, FINAL, con su cuenta    |
| B13  | Hoyo validado / sin validar / con raya validada      | Golpes y puntos / sin jugar / raya  |
| B14  | Golpes recibidos y par de su barra                   | Los de la vista, tal cual           |
| B19  | Foursomes: la bola del bando, de su primer jugador   | Los dos nombres, sin puntos         |
| A20  | Jugador que no está en el partido / que no se ve     | ShareTargetNotFoundError            |
| A18  | Stroke play: un compañero de partida                 | Su tarjeta, en juego mientras juega |
| A18  | Stroke play: tarjeta entregada                       | FINAL                               |
| A14  | Ryder sin empezar                                    | Estado None                         |
| R1   | Ryder en juego: golpes recibidos de cada hoyo        | De `strokes_received`, en los 18    |
|      |                                                      | (dos en un hoyo, si los recibe)     |
| R2   | Ryder acabado 5&4                                    | También en los hoyos sin jugar; la  |
|      |                                                      | cuenta, solo los jugados            |
| R3   | Foursomes de verdad                                  | Los de la bola del bando            |
| R4   | Stroke play a medias                                 | Los de la vista en los 18; la       |
|      |                                                      | cuenta, solo los jugados            |
"""

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.partidas_dto import (
    TeeGroupHoleDTO,
    TeeGroupScoringPlayerDTO,
    TeeGroupTotalsDTO,
)
from src.modules.competition.application.exceptions import MatchNotFoundError, PartidaNotFoundError
from src.modules.competition.application.services.lo_jugado_de_una_privada import NoPuedeVerloError
from src.modules.share.application.exceptions import ShareTargetNotFoundError
from src.modules.share.domain.value_objects.instantanea import EstadoDelJuego, TarjetaDelJugador
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
from src.modules.share.infrastructure.adapters.tarjetas_de_competition_adapter import (
    LectorDeTarjetasDeTorneoAdapter,
)
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio

TORNEO, PARTIDO, PARTIDA = uuid4(), uuid4(), uuid4()
DIA_DE_LA_FRANJA = date(2026, 12, 20)
# Fijos: van en los ids de la parametrización, que tienen que ser iguales en cada proceso
ANA, LUIS, EVA, PAU = (f"00000000-0000-4000-8000-00000000000{i}" for i in range(1, 5))
YO = UserId.generate()


class _Caso:
    def __init__(self, respuesta):
        self.respuesta = respuesta
        self.llamadas: list[tuple] = []

    async def execute(self, *args, **kwargs):
        self.llamadas.append((args, kwargs))
        if isinstance(self.respuesta, Exception):
            raise self.respuesta
        return self.respuesta


class _Uow(SimpleNamespace):
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None


class _Repo:
    def __init__(self, cosas):
        self.cosas = cosas

    async def find_by_id(self, id_):
        return self.cosas.get(id_.value)


def _uow():
    torneo = SimpleNamespace(name=SimpleNamespace(value="Copa de Invierno"))
    franja = uuid4()
    partida = SimpleNamespace(
        competition_id=SimpleNamespace(value=TORNEO), round_id=SimpleNamespace(value=franja)
    )
    return _Uow(
        competitions=_Repo({TORNEO: torneo}),
        partidas=_Repo({PARTIDA: partida}),
        rounds=_Repo({franja: SimpleNamespace(round_date=DIA_DE_LA_FRANJA)}),
    )


def _jugador(user_id, team, hcp=14, recibe=None):
    return SimpleNamespace(
        # Los hoyos donde recibe (uno repetido: dos golpes en ese hoyo)
        strokes_received=list(range(1, hcp + 1)) if recibe is None else recibe,
        user_id=user_id,
        user_name={ANA: "Ana G.", LUIS: "Luis P.", EVA: "Eva R.", PAU: "Pau T."}[user_id],
        team=team,
        playing_handicap=hcp,
        hole_card=[SimpleNamespace(hole_number=n, par=4 if n != 3 else 3) for n in range(1, 19)],
    )


def _golpe(user_id, golpes, estado="match", recibidos=1):
    return SimpleNamespace(
        user_id=user_id,
        own_score=golpes,
        validation_status=estado,
        strokes_received_this_hole=recibidos,
    )


def _vista_ryder(formato="SINGLES", estado="COMPLETED", jugadores=None, golpes=None):
    jugadores = jugadores or [_jugador(ANA, "A"), _jugador(LUIS, "B")]
    golpes = golpes or {1: 5, 2: None, 3: 3}
    scores = [
        SimpleNamespace(
            hole_number=n,
            player_scores=[
                # La vista de la Ryder da la validación en minúsculas
                _golpe(jugadores[0].user_id, g, "pending" if n == 4 else "match"),
                _golpe(jugadores[-1].user_id, 4),
            ],
        )
        for n, g in {**golpes, 4: 6}.items()
    ]
    return SimpleNamespace(
        match_format=formato,
        match_status=estado,
        competition_id=str(TORNEO),
        round_info=SimpleNamespace(golf_course_name="La Reserva", date="2026-12-13"),
        players=jugadores,
        scores=scores,
    )


class _Bloqueos:
    def __init__(self, bloqueados):
        self.bloqueados = bloqueados

    async def find_blocked_ids(self, user_id):
        """Los bloqueos en los dos sentidos de quien comparte."""
        return [UserId(b) for b in self.bloqueados] if user_id == YO else []


def _lector(ryder=None, partida=None, bloqueados=()):
    return LectorDeTarjetasDeTorneoAdapter(
        uow=_uow(),
        partido=_Caso(ryder),
        partida=_Caso(partida),
        social=_Uow(friendships=_Bloqueos(set(bloqueados))),
    )


async def _lee(lector, scope, target, subject):
    return await lector.lee(scope, target, YO, False, kind=ShareKind.SCORECARD, subject_id=subject)


async def test_a17_b13_ryder_card_of_a_visible_player():
    """
    Given: un individual terminado de la Ryder: Ana hace 5 en el 1, raya en el 2 y 3 en el
        3 (par 3); el 4 sin validar
    When: se lee la tarjeta de Ana
    Then: su tarjeta (18 hoyos, tres jugados), FINAL, con su cuenta; título del torneo y
        subtítulo del campo con su par
    """
    lector = _lector(ryder=_vista_ryder())

    leida = await _lee(lector, ShareScope.RYDER_MATCH, PARTIDO, ANA)

    tarjeta = leida.contenido
    assert isinstance(tarjeta, TarjetaDelJugador)
    assert (tarjeta.nombres, tarjeta.con_puntos) == (("Ana G.",), True)
    assert len(tarjeta.hoyos) == 18
    uno, dos, tres, cuatro = tarjeta.hoyos[:4]
    assert (uno.golpes, uno.par, uno.recibidos, uno.puntos) == (5, 4, 1, 2)
    assert (dos.golpes, dos.raya, dos.puntos) == (None, True, 0)
    assert (tres.golpes, tres.par, tres.puntos) == (3, 3, 3)
    assert not cuatro.jugado
    assert leida.estado is EstadoDelJuego.FINAL
    assert (leida.titulo, leida.subtitulo) == ("Copa de Invierno", "La Reserva · Par 71")
    assert leida.dia == date(2026, 12, 13)
    assert leida.player_ids == (uuid_de(ANA),)


def uuid_de(texto):
    from uuid import UUID

    return UUID(texto)


async def test_b19_foursomes_card_is_the_pairs_ball_without_points():
    """
    Given: un foursomes (Ana y Eva en A, la bola a nombre de Ana; Luis y Pau en B)
    When: se lee la tarjeta de Eva
    Then: la de la pareja, con la bola de Ana, los dos nombres y sin puntos
    """
    jugadores = [_jugador(ANA, "A"), _jugador(EVA, "A"), _jugador(LUIS, "B"), _jugador(PAU, "B")]
    lector = _lector(ryder=_vista_ryder("FOURSOMES", jugadores=jugadores))

    leida = await _lee(lector, ShareScope.RYDER_MATCH, PARTIDO, EVA)

    assert leida.contenido.nombres == ("Ana G.", "Eva R.")
    assert leida.contenido.con_puntos is False
    assert leida.contenido.hoyos[0].golpes == 5
    assert leida.player_ids == (uuid_de(ANA), uuid_de(EVA))


@pytest.mark.parametrize(
    ("vista", "jugador"),
    [
        (NoPuedeVerloError(), ANA),
        (MatchNotFoundError("x"), ANA),
        ("partido", EVA),
    ],
)
async def test_a20_player_not_in_the_match_or_not_visible_is_not_found(vista, jugador):
    """
    Given: un partido que no se ve, que no existe, o un jugador que no está en él
    When: se lee su tarjeta
    Then: ShareTargetNotFoundError
    """
    lector = _lector(ryder=_vista_ryder() if vista == "partido" else vista)

    with pytest.raises(ShareTargetNotFoundError):
        await _lee(lector, ShareScope.RYDER_MATCH, PARTIDO, jugador)


@pytest.mark.parametrize(
    ("estado", "esperado"),
    [
        ("SCHEDULED", None),
        ("IN_PROGRESS", EstadoDelJuego.LIVE),
        ("WALKOVER", EstadoDelJuego.FINAL),
    ],
)
async def test_a14_ryder_card_state_follows_the_match(estado, esperado):
    """
    Given: un partido sin empezar, en juego o terminado por walkover
    When: se lee la tarjeta
    Then: sin estado, LIVE o FINAL
    """
    leida = await _lee(
        _lector(ryder=_vista_ryder(estado=estado)), ShareScope.RYDER_MATCH, PARTIDO, ANA
    )

    assert leida.estado is esperado


def _vista_partida(estado_de_tarjeta="JUGANDO"):
    hoyos = [
        TeeGroupHoleDTO(
            hole=n,
            par=4,
            strokes_received=1 if n <= 14 else 0,
            own_score={1: 5, 2: None, 3: 4}.get(n),
            own_submitted=n <= 3,
            marker_score={1: 5, 2: None, 3: 4}.get(n),
            marker_submitted=n <= 3,
            status="MATCH" if n <= 2 else ("MISMATCH" if n == 3 else "PENDING"),
        )
        for n in range(1, 19)
    ]
    jugador = TeeGroupScoringPlayerDTO(
        user_id=uuid_de(LUIS),
        name="Luis P.",
        playing_handicap=14,
        tee_color="YELLOW",
        card_status=estado_de_tarjeta,
        marks_user_id=None,
        marked_by_user_id=None,
        holes=hoyos,
        totals=TeeGroupTotalsDTO(
            thru=2,
            points=2,
            gross_points=1,
            gross=12,
            net=10,
            to_par_net=2,
            to_par_gross=4,
            complete=False,
        ),
    )
    return SimpleNamespace(
        players=[jugador],
        golf_course_name="Abama",
        status="EN_JUEGO",
    )


@pytest.mark.parametrize(
    ("tarjeta", "esperado"),
    [("JUGANDO", EstadoDelJuego.LIVE), ("ENTREGADA", EstadoDelJuego.FINAL)],
)
async def test_a18_stroke_play_card_of_a_group_mate(tarjeta, esperado):
    """
    Given: la partida de stroke play de Luis: 5 en el 1, raya en el 2 (los dos validados) y
        el 3 sin coincidir
    When: se lee su tarjeta, jugando o ya entregada
    Then: dos hoyos jugados (la raya, 0 puntos), el 3 sin contar; LIVE o FINAL
    """
    lector = _lector(partida=_vista_partida(tarjeta))

    leida = await _lee(lector, ShareScope.STROKE_GROUP, PARTIDA, uuid_de(LUIS))

    hoyos = leida.contenido.hoyos
    assert (hoyos[0].golpes, hoyos[0].puntos) == (5, 2)
    assert (hoyos[1].raya, hoyos[1].puntos) == (True, 0)
    assert not hoyos[2].jugado
    assert leida.estado is esperado
    assert leida.titulo == "Copa de Invierno"
    assert leida.subtitulo == "Abama · Par 72"
    assert leida.dia == DIA_DE_LA_FRANJA


@pytest.mark.parametrize("error", [NoPuedeVerloError(), PartidaNotFoundError("x")])
async def test_a20_stroke_play_card_not_visible_is_not_found(error):
    """Given: una partida que no se ve o no existe When: su tarjeta Then: no encontrada."""
    with pytest.raises(ShareTargetNotFoundError):
        await _lee(_lector(partida=error), ShareScope.STROKE_GROUP, PARTIDA, uuid_de(LUIS))


@pytest.mark.parametrize("scope", [ShareScope.RYDER_MATCH, ShareScope.STROKE_GROUP])
async def test_m2_card_of_someone_with_a_block_is_not_found(scope):
    """
    Given: un bloqueo (en cualquier sentido) entre quien comparte y Ana
    When: comparte la tarjeta de Ana, de la Ryder o de su partida de stroke play
    Then: ShareTargetNotFoundError, el 404 de no verla
    """
    partida = _vista_partida()
    ana_en_la_partida = partida.players[0].user_id
    bloqueados = {ANA, ana_en_la_partida}
    lector = _lector(ryder=_vista_ryder(), partida=partida, bloqueados=bloqueados)
    destino, sujeto = (
        (PARTIDO, ANA) if scope is ShareScope.RYDER_MATCH else (PARTIDA, ana_en_la_partida)
    )

    with pytest.raises(ShareTargetNotFoundError):
        await _lee(lector, scope, destino, sujeto)


async def test_read_ryder_card_in_play_takes_strokes_from_every_hole_where_he_receives():
    """
    Given: un individual en juego donde Ana recibe en los hoyos 1, 2, 3 y dos veces en el 5
        (la vista de cada golpe dice otra cosa: no cuenta), y ha jugado del 1 al 3
    When: se lee su tarjeta (R1)
    Then: los golpes de cada hoyo salen de `strokes_received` en los 18 (dos en el 5, 0 en el
        4 y en el 18); la cuenta de la tarjeta, solo los de lo jugado (3)
    """
    jugadores = [_jugador(ANA, "A", recibe=[1, 2, 3, 5, 5]), _jugador(LUIS, "B", recibe=[])]
    vista = _vista_ryder(estado="IN_PROGRESS", jugadores=jugadores)
    for entrada in vista.scores:
        for golpe in entrada.player_scores:
            golpe.strokes_received_this_hole = 9

    leida = await _lee(_lector(ryder=vista), ShareScope.RYDER_MATCH, PARTIDO, ANA)

    recibidos = [h.recibidos for h in leida.contenido.hoyos]
    assert recibidos == [1, 1, 1, 0, 2] + [0] * 13
    assert leida.contenido.golpes_recibidos == 3
    assert leida.estado is EstadoDelJuego.LIVE


async def test_read_ryder_card_finished_early_marks_strokes_on_the_holes_not_played():
    """
    Given: un individual acabado 5&4 (jugados del 1 al 14) donde Ana recibe en el 2, el 14,
        el 15 y el 16
    When: se lee su tarjeta (R2)
    Then: los del 15 y el 16 están en sus hoyos, sin jugar; la cuenta, 2 (el 2 y el 14)
    """
    jugadores = [_jugador(ANA, "A", recibe=[2, 14, 15, 16]), _jugador(LUIS, "B", recibe=[])]
    vista = _vista_ryder(jugadores=jugadores, golpes=dict.fromkeys(range(1, 15), 5))

    leida = await _lee(_lector(ryder=vista), ShareScope.RYDER_MATCH, PARTIDO, ANA)

    hoyos = leida.contenido.hoyos
    assert [h.numero for h in hoyos if h.recibidos] == [2, 14, 15, 16]
    assert not hoyos[14].jugado and hoyos[14].recibidos == 1
    assert leida.contenido.golpes_recibidos == 2


async def test_read_foursomes_card_takes_strokes_of_the_sides_ball():
    """
    Given: un foursomes donde la bola de Ana y Eva recibe en el 1 y el 3 (en la de Ana, su
        primer jugador)
    When: Eva lee la tarjeta (R3)
    Then: los golpes de la bola del bando, en sus hoyos
    """
    jugadores = [
        _jugador(ANA, "A", recibe=[1, 3]),
        _jugador(EVA, "A", recibe=[7]),
        _jugador(LUIS, "B", recibe=[]),
        _jugador(PAU, "B", recibe=[]),
    ]
    vista = _vista_ryder("FOURSOMES", jugadores=jugadores)

    leida = await _lee(_lector(ryder=vista), ShareScope.RYDER_MATCH, PARTIDO, EVA)

    assert [h.numero for h in leida.contenido.hoyos if h.recibidos] == [1, 3]
    assert leida.contenido.golpes_recibidos == 2


async def test_read_stroke_play_card_half_played_keeps_strokes_on_every_hole():
    """
    Given: la partida de stroke play de Luis, que recibe en los hoyos 1 a 14 y lleva el 1 y
        el 2 validados
    When: se lee su tarjeta (R4)
    Then: los golpes de cada hoyo, tal cual en los 18; la cuenta, solo los de lo jugado (2)
    """
    leida = await _lee(
        _lector(partida=_vista_partida()), ShareScope.STROKE_GROUP, PARTIDA, uuid_de(LUIS)
    )

    assert [h.recibidos for h in leida.contenido.hoyos] == [1] * 14 + [0] * 4
    assert leida.contenido.golpes_recibidos == 2


@pytest.mark.parametrize(
    ("campo", "hoyos", "esperado"),
    [
        ("La Reserva", 18, "La Reserva · Par 72"),
        ("Golf de Meis - Par 72", 18, "Golf de Meis - Par 72"),
        ("Pitch & Putt (par 36)", 9, "Pitch & Putt (par 36)"),
        ("PAR72 Club", 18, "PAR72 Club"),
        ("Golf Par-72", 18, "Golf Par-72"),
        ("Golf Par.72", 18, "Golf Par.72"),
        # El número del nombre no es el par de la vuelta: el par real
        ("Par 3 Valencia", 18, "Par 3 Valencia · Par 72"),
        ("Golf de Meis - Par 72", 9, "Golf de Meis - Par 72 · Par 36"),
        ("Parador de El Saler", 18, "Parador de El Saler · Par 72"),
        ("Campo Par", 18, "Campo Par · Par 72"),
        # «par» dentro de otra palabra no es su par
        ("Spar 72 Golf", 18, "Spar 72 Golf · Par 72"),
        (None, 18, None),
        ("", 18, None),
    ],
)
def test_subtitle_omits_the_par_only_when_the_course_name_says_the_same_par(campo, hoyos, esperado):
    """
    Given: el nombre de un campo, con o sin par, y una tarjeta de 18 o de 9 hoyos (par 4)
    When: se compone el subtítulo de la tarjeta (iPhone de Agustín, 17 dic 2026)
    Then: si el nombre dice el mismo par que la vuelta («Par 72», «Par-72», «Par.72»),
        el nombre tal cual; si no, «· Par N» con el par real
    """
    from src.modules.share.domain.value_objects.instantanea import HoyoDeLaTarjeta
    from src.modules.share.infrastructure.adapters.tarjetas_de_competition_adapter import (
        subtitulo,
    )

    de_la_vuelta = [HoyoDeLaTarjeta.de(n, 4, None, False, 0) for n in range(1, hoyos + 1)]

    assert subtitulo(campo, de_la_vuelta) == esperado


async def test_read_ryder_card_on_a_course_named_with_its_par_says_it_once():
    """
    Given: un partido de la Ryder en «Golf de Meis - Par 71», cuyos hoyos suman 71
    When: se lee la tarjeta
    Then: el subtítulo es el nombre del campo, sin «· Par 71» repetido
    """
    vista = _vista_ryder()
    vista.round_info.golf_course_name = "Golf de Meis - Par 71"

    leida = await _lee(_lector(ryder=vista), ShareScope.RYDER_MATCH, PARTIDO, ANA)

    assert leida.subtitulo == "Golf de Meis - Par 71"
