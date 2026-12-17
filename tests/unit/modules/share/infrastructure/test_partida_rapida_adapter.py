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
| A17  | Partida cancelada                                    | ShareTargetNotFoundError            |
| B23  | Tarjeta de una partida con fecha                     | El instante, sin día (lo pone crear)|
| R5   | Tarjeta de una en juego, a medias                    | Golpes recibidos en los 18; la      |
|      |                                                      | cuenta, solo los jugados            |
| R6   | Tarjeta de una acabada con nueve hoyos               | La cuenta, los de esos nueve        |

La clasificación y el match play terminados, con el cálculo de Actividad, en
`test_partida_rapida_coincide_con_actividad.py`.
"""

from datetime import datetime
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
from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    TarjetaDelJugador,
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
    return LectorDePartidaRapidaAdapter(
        compartida=_Compartida(vista), campos=campos, como_acabo=_SinCalculo()
    )


class _SinCalculo:
    """La tarjeta y lo que no está terminado no llegan al cálculo de cómo acabó."""

    async def de(self, quick_match_id):
        raise AssertionError("No debía calcular cómo acabó la partida")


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
    assert (tarjeta.nombres, tarjeta.con_puntos) == (("Ana G.",), True)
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


async def test_b23_card_keeps_the_moment_and_leaves_the_day_to_create():
    """
    Given: una partida jugada el 20 dic a las 23:30 UTC
    When: se lee la tarjeta de un participante
    Then: lleva el instante y no el día: el día lo saca crear en la zona de quien comparte
    """
    ana = _participante("Ana G.")
    lector = await _escena([ana], [{1: 4}])
    lector._compartida.respuesta.played_at = datetime(2026, 12, 20, 23, 30)

    leida = await _lee(lector, ShareKind.SCORECARD, ana.participant_id)

    assert (leida.dia, leida.jugada_en) == (None, datetime(2026, 12, 20, 23, 30))


async def test_m2_foursomes_card_with_a_hidden_partner_is_not_found():
    """
    Given: un foursomes donde quien mira no puede ver a Ana (bloqueo: sin nombre ni cuenta),
        la dueña de la bola del bando A
    When: se lee la tarjeta de su compañero Luis
    Then: ShareTargetNotFoundError: la tarjeta es de la pareja, y a Ana no la ve
    """
    ana, luis = _participante("Ana G.", "A"), _participante("Luis P.", "A")
    eva, pau = _participante("Eva R.", "B"), _participante("Pau T.", "B")
    ana.name, ana.user_id = None, None
    lector = await _escena(
        [ana, luis, eva, pau],
        [{1: 5}, {}, {1: 4}, {}],
        formato="FOURSOMES",
        estado="IN_PROGRESS",
    )

    with pytest.raises(ShareTargetNotFoundError):
        await _lee(lector, ShareKind.SCORECARD, luis.participant_id)


async def test_read_quick_match_card_half_played_keeps_strokes_on_every_hole():
    """
    Given: una partida rápida en juego donde Ana recibe uno en cada hoyo y lleva cinco
    When: se lee su tarjeta (R5)
    Then: un golpe en cada uno de los 18; la cuenta, los de lo jugado (5)
    """
    ana = _participante("Ana G.")
    lector = await _escena([ana], [dict.fromkeys(range(1, 6), 5)], estado="IN_PROGRESS")

    leida = await _lee(lector, ShareKind.SCORECARD, ana.participant_id)

    assert [h.recibidos for h in leida.contenido.hoyos] == [1] * 18
    assert leida.contenido.golpes_recibidos == 5


async def test_read_quick_match_card_finished_with_nine_holes_counts_those_nine():
    """
    Given: una partida rápida acabada con nueve hoyos, uno recibido en cada hoyo
    When: se lee su tarjeta (R6)
    Then: la cuenta, los de esos nueve
    """
    ana = _participante("Ana G.")
    lector = await _escena([ana], [dict.fromkeys(range(1, 10), 5)])

    leida = await _lee(lector, ShareKind.SCORECARD, ana.participant_id)

    assert leida.contenido.jugados == 9
    assert leida.contenido.golpes_recibidos == 9
