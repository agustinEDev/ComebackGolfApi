"""
La tarjeta de un jugador de un torneo, con los casos de uso de competition (ADR-068, API-2).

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


def _jugador(user_id, team, hcp=14):
    return SimpleNamespace(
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
    assert (tarjeta.nombres, tarjeta.hcp_de_juego, tarjeta.con_puntos) == (("Ana G.",), 14, True)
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
