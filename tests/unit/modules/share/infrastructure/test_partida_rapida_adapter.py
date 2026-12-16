"""
La tarjeta y la clasificación de una partida rápida, vistas desde compartir (ADR-068, API-2).

| Caso | Situación                                            | Resultado                           |
|------|------------------------------------------------------|-------------------------------------|
| A19  | Tarjeta de un participante que se ve                 | Sus hoyos, con el par de su barra   |
| A19  | Tarjeta de un invitado sin cuenta                    | Su nombre; su sitio sin cuenta      |
| B16  | Hoyo con raya (anotado sin número)                   | Raya, 0 puntos                      |
| B19  | Foursomes: la bola del bando                         | La pareja, sin puntos               |
| A20  | Participante que no está / partida que no se ve      | ShareTargetNotFoundError            |
| A16  | Clasificación de una en juego o pendiente            | ShareNotAvailableError NOT_FINISHED |
| B12  | Clasificación Stableford terminada                   | Por puntos, con HCP de juego        |
| B12  | Clasificación Medal terminada                        | Por neto respecto al par            |
| B12  | Match play terminado                                 | Jugadores y resultado               |
| A14  | Match play terminado sin resultado                   | NO_RESULT                           |
| A17  | Partida cancelada                                    | ShareTargetNotFoundError            |
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.golf_course.infrastructure.persistence.in_memory.in_memory_golf_course_unit_of_work import (
    InMemoryGolfCourseUnitOfWork,
)
from src.modules.quick_match.application.exceptions import (
    QuickMatchNotFoundError,
    QuickMatchNotSharedError,
)
from src.modules.share.application.exceptions import (
    MotivoNoDisponible,
    ShareNotAvailableError,
    ShareTargetNotFoundError,
)
from src.modules.share.application.ports.lectura_port import TablaLeida
from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    PartidoRyder,
    TarjetaDelJugador,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
from src.modules.share.infrastructure.adapters.partida_rapida_adapter import (
    LectorDePartidaRapidaAdapter,
)
from src.modules.user.domain.value_objects.user_id import UserId
from tests.unit.modules.user.application.use_cases.test_get_player_stats_use_case import (
    create_golf_course,
)

pytestmark = pytest.mark.asyncio

YO = UserId.generate()
RAPIDA = uuid4()


class _Compartida:
    def __init__(self, respuesta):
        self.respuesta = respuesta
        self.llamadas: list[tuple] = []

    async def execute(self, *args):
        self.llamadas.append(args)
        if isinstance(self.respuesta, Exception):
            raise self.respuesta
        return self.respuesta


def _participante(nombre, team=None, cuenta=True, handicap=10.0):
    pid = uuid4()
    return SimpleNamespace(
        participant_id=pid,
        user_id=pid if cuenta else None,
        name=nombre if cuenta else None,
        first_name=None if cuenta else nombre.split()[0],
        last_name=None if cuenta else nombre.split()[1],
        is_guest=not cuenta,
        handicap=handicap,
        team=team,
        tee_color="YELLOW",
        tee_gender="MALE",
    )


async def _escena(
    participantes,
    golpes,
    *,
    estado="COMPLETED",
    formato=None,
    puntos="STABLEFORD",
    standing=None,
    hcp=None,
):
    """La vista compartida de una partida en el campo de par 72 de las estadísticas."""
    campos = InMemoryGolfCourseUnitOfWork()
    campo = await create_golf_course(campos, UserId.generate())
    vista = SimpleNamespace(
        id=RAPIDA,
        golf_course_id=campo.id.value,
        name=None,
        status=estado,
        match_format=formato,
        scoring_format=None if formato else puntos,
        participants=participantes,
        hole_scores=[
            SimpleNamespace(hole_number=n, participant_id=p.participant_id, score=g)
            for p, hoyos in zip(participantes, golpes, strict=True)
            for n, g in hoyos.items()
        ],
        participant_strokes=[
            SimpleNamespace(
                participant_id=p.participant_id,
                playing_handicap=(hcp or {}).get(i, 18),
                strokes_by_hole=dict.fromkeys(range(1, 19), 1),
            )
            for i, p in enumerate(participantes)
        ],
        standing=standing,
        played_at=None,
    )
    return LectorDePartidaRapidaAdapter(compartida=_Compartida(vista), campos=campos)


async def _lee(lector, kind, subject=None):
    return await lector.lee(
        ShareScope.QUICK_MATCH, RAPIDA, YO, False, kind=kind, subject_id=subject
    )


async def test_a19_b16_card_of_a_participant_with_a_pickup():
    """
    Given: una partida terminada donde Ana hace 5 en el 1 y raya en el 2
    When: se lee su tarjeta
    Then: par 4 de su barra, 1 golpe recibido, 2 puntos en el 1 y raya con 0 en el 2; FINAL,
        título del campo y su par; su cuenta
    """
    ana = _participante("Ana G.")
    lector = await _escena([ana], [{1: 5, 2: None}])

    leida = await _lee(lector, ShareKind.SCORECARD, ana.participant_id)

    tarjeta = leida.contenido
    assert isinstance(tarjeta, TarjetaDelJugador)
    assert (tarjeta.nombres, tarjeta.hcp_de_juego, tarjeta.con_puntos) == (("Ana G.",), 18, True)
    assert (tarjeta.hoyos[0].golpes, tarjeta.hoyos[0].par, tarjeta.hoyos[0].puntos) == (5, 4, 2)
    assert (tarjeta.hoyos[1].raya, tarjeta.hoyos[1].puntos) == (True, 0)
    assert tarjeta.jugados == 2
    assert leida.estado is EstadoDelJuego.FINAL
    assert (leida.titulo, leida.subtitulo) == ("Test Golf Club", "Test Golf Club · Par 72")
    assert leida.player_ids == (ana.participant_id,)


async def test_a19_card_of_a_guest_without_account():
    """
    Given: un invitado sin cuenta
    When: se lee su tarjeta
    Then: con su nombre y sin cuenta en `player_ids`
    """
    invitado = _participante("Pepe Ruiz", cuenta=False)
    lector = await _escena([invitado], [{1: 4}])

    leida = await _lee(lector, ShareKind.SCORECARD, invitado.participant_id)

    assert leida.contenido.nombres == ("Pepe Ruiz",)
    assert leida.player_ids == (None,)


async def test_b19_foursomes_card_is_the_pairs_ball():
    """
    Given: un foursomes (la bola del bando A a nombre de Ana)
    When: se lee la tarjeta de su compañero
    Then: la de la pareja, con la bola de Ana y sin puntos
    """
    ana, luis = _participante("Ana G.", "A"), _participante("Luis P.", "A")
    eva, pau = _participante("Eva R.", "B"), _participante("Pau T.", "B")
    lector = await _escena(
        [ana, luis, eva, pau],
        [{1: 5}, {}, {1: 4}, {}],
        formato="FOURSOMES",
        estado="IN_PROGRESS",
    )

    leida = await _lee(lector, ShareKind.SCORECARD, luis.participant_id)

    assert leida.contenido.nombres == ("Ana G.", "Luis P.")
    assert (leida.contenido.con_puntos, leida.contenido.hoyos[0].golpes) == (False, 5)
    assert leida.estado is EstadoDelJuego.LIVE


@pytest.mark.parametrize(
    "vista", [QuickMatchNotFoundError("x"), QuickMatchNotSharedError("x"), "otro", "cancelada"]
)
async def test_a20_a17_not_visible_unknown_or_cancelled_is_not_found(vista):
    """
    Given: una partida que no existe, que no se ve, un participante que no está en ella, o
        una cancelada
    When: se lee
    Then: ShareTargetNotFoundError
    """
    ana = _participante("Ana G.")
    lector = await _escena(
        [ana], [{1: 4}], estado="CANCELLED" if vista == "cancelada" else "COMPLETED"
    )
    if isinstance(vista, Exception):
        lector._compartida.respuesta = vista

    with pytest.raises(ShareTargetNotFoundError):
        await _lee(lector, ShareKind.SCORECARD, uuid4() if vista == "otro" else ana.participant_id)


@pytest.mark.parametrize("estado", ["IN_PROGRESS", "PENDING"])
async def test_a16_standings_of_an_unfinished_match_are_not_finished(estado):
    """
    Given: una partida en juego o pendiente
    When: se lee su clasificación
    Then: ShareNotAvailableError NOT_FINISHED
    """
    lector = await _escena([_participante("Ana G.")], [{1: 4}], estado=estado)

    with pytest.raises(ShareNotAvailableError) as error:
        await _lee(lector, ShareKind.STANDINGS)

    assert error.value.reason is MotivoNoDisponible.NOT_FINISHED


async def test_b12_stableford_standings_by_points_with_playing_handicap():
    """
    Given: un Stableford de tres terminado (18 hoyos): Ana a 4, Luis a 5, Eva a 6
    When: se lee su clasificación
    Then: Ana 1.ª (54 puntos), Luis 2.º, Eva 3.ª; cada fila con su HCP de juego y golpes
    """
    ana, luis, eva = _participante("Ana G."), _participante("Luis P."), _participante("Eva R.")
    golpes = [dict.fromkeys(range(1, 19), g) for g in (4, 5, 6)]
    lector = await _escena(
        [eva, ana, luis], [golpes[2], golpes[0], golpes[1]], hcp={0: 20, 1: 12, 2: 16}
    )

    leida = await _lee(lector, ShareKind.STANDINGS)

    tabla = leida.contenido
    assert isinstance(tabla, TablaLeida) and tabla.tipo is TipoDeTabla.STABLEFORD
    assert [(f.puesto, f.nombre, f.valor) for f in tabla.filas] == [
        (1, "Ana G.", 54),
        (2, "Luis P.", 36),
        (3, "Eva R.", 18),
    ]
    assert [f.hcp for f in tabla.filas] == [12, 16, 20]
    assert tabla.filas[0].golpes_brutos == 72
    assert tabla.filas[0].user_id == ana.user_id
    assert leida.estado is EstadoDelJuego.FINAL


async def test_b12_medal_standings_by_net_to_par():
    """
    Given: un Medal de dos terminado: Ana a 5 (neto par), Luis a 4 (neto -18)
    When: se lee su clasificación
    Then: Luis 1.º con -18, Ana 2.ª con 0
    """
    ana, luis = _participante("Ana G."), _participante("Luis P.")
    lector = await _escena(
        [ana, luis],
        [dict.fromkeys(range(1, 19), 5), dict.fromkeys(range(1, 19), 4)],
        puntos="MEDAL",
    )

    tabla = (await _lee(lector, ShareKind.STANDINGS)).contenido

    assert tabla.tipo is TipoDeTabla.MEDAL
    assert [(f.puesto, f.nombre, f.valor) for f in tabla.filas] == [
        (1, "Luis P.", -18),
        (2, "Ana G.", 0),
    ]


async def test_b12_match_play_standings_are_the_result():
    """
    Given: un individual de match play terminado 2&1 para Ana
    When: se lee su clasificación
    Then: sus jugadores y el resultado, sin nombres de equipo
    """
    ana, luis = _participante("Ana G."), _participante("Luis P.")
    standing = SimpleNamespace(status="2&1", leading_team="A", holes_played=17, is_decided=True)
    lector = await _escena([ana, luis], [{1: 4}, {1: 5}], formato="SINGLES", standing=standing)

    leida = await _lee(lector, ShareKind.STANDINGS)

    assert leida.contenido == PartidoRyder(
        "SINGLES", "", "", ("Ana G.",), ("Luis P.",), "2&1", "A", None
    )
    assert leida.player_ids == (ana.user_id, luis.user_id)


async def test_a14_finished_match_play_without_result_cannot_be_shared():
    """Given: un match play terminado sin resultado When: su clasificación Then: NO_RESULT."""
    ana, luis = _participante("Ana G."), _participante("Luis P.")
    lector = await _escena([ana, luis], [{}, {}], formato="SINGLES", standing=None)

    with pytest.raises(ShareNotAvailableError) as error:
        await _lee(lector, ShareKind.STANDINGS)

    assert error.value.reason is MotivoNoDisponible.NO_RESULT
