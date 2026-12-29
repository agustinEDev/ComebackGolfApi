"""
Las partidas de stroke play que nadie termina se cierran solas (28 dic 2026).

Tabla aprobada por Agustín:

1. 18 hoyos validados → entregada.
2. A medias, o con hoyos sin validar → retirado.
3. Sin ningún golpe → no presentado.
4. Tarjeta ya cerrada → no se toca.
5. Partida en juego con el plazo vencido → se cierra.
6. Partida que nunca empezó, con el plazo vencido y el torneo en juego → todos no
   presentados. Si en el torneo nadie ha anotado nada, no se toca.
7. Partida ya acabada → no se toca.
8. Plazo sin vencer → no se toca, aunque falte un segundo.
9. Competición que no está en juego → no se toca.
10. Varias jornadas → cada una con su plazo.
11. La competición no se termina sola.
12. Una partida tocada hace menos de 24 horas descansa (reabrir una tarjeta, corregir
    un hoyo); después se vuelve a cerrar. Al organizador, a mano, no le espera.
13. Un golpe que llega después del cierre no cambia la tarjeta.
14. Solo el número del icono de los jugadores de lo que cierra.
15. La competición se bloquea antes que las partidas, y el plazo se relee.
"""

import logging
from datetime import UTC, date, datetime, timedelta

import pytest

from src.modules.competition.application.dto.competition_dto import CompleteCompetitionRequestDTO
from src.modules.competition.application.use_cases.cerrar_franjas_pasadas_de_plazo_use_case import (
    CerrarFranjasPasadasDePlazoUseCase,
    ClosedTeeWindows,
)
from src.modules.competition.application.use_cases.complete_competition_use_case import (
    CompleteCompetitionUseCase,
)
from src.modules.competition.application.use_cases.organizador_de_partidas_use_case import (
    CerrarFranjaUseCase,
    ReabrirTarjetaUseCase,
)
from src.modules.competition.domain.entities.golpe_de_partida import GolpeDePartida
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.estado_de_tarjeta import EstadoDeTarjeta
from src.modules.competition.domain.value_objects.estado_partida import EstadoPartida
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_partida_repository import (
    InMemoryPartidaRepository,
)
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_round_repository import (
    InMemoryRoundRepository,
)
from tests.unit.modules.competition.application.use_cases.test_anotar_hoyo_de_partida_use_case import (
    _anotar,
    _partida as _partida_sin_salir,
)
from tests.unit.modules.competition.application.use_cases.test_entregar_tarjeta_de_partida_use_case import (
    _en_juego as _partida_empezada,
    _validar,
)
from tests.unit.modules.competition.application.use_cases.test_generar_partidas_use_case import (
    _Escenario,
)

pytestmark = pytest.mark.asyncio

# La jornada es el viernes 11 oct 2030 en Madrid (UTC+2): se cierra al acabar
# el sábado, las 00:00 del domingo en el campo
PLAZO = datetime(2030, 10, 12, 22, 0, tzinfo=UTC)
UN_SEGUNDO = timedelta(seconds=1)
UN_DIA = timedelta(hours=24)


async def _torneo(escenario, estado=CompetitionStatus.IN_PROGRESS):
    """El torneo, en juego (alguien anotó ya) salvo que se diga otra cosa."""
    competicion = await escenario.uow.competitions.find_by_id(escenario.competicion.id)
    competicion._status = estado
    await escenario.uow.competitions.update(competicion)
    # Los guardados se apuntan con el reloj del escenario, como `updated_at`
    escenario.uow.partidas._reloj = lambda: escenario.ahora
    return escenario


ANTES = datetime(2030, 10, 10, 9, 0, tzinfo=UTC)


async def _con_un_golpe(escenario, partida):
    """Alguien anotó en ella: el torneo ya se ha jugado."""
    en_juego = await escenario.uow.partidas.find_by_id(partida.id)
    if not en_juego.empezada:
        en_juego.empezar()
        await escenario.uow.partidas.guardar([en_juego])
    jugador = en_juego.user_ids[0]
    golpe = GolpeDePartida.crear(
        en_juego.id, en_juego.round_id, en_juego.competition_id, jugador, 1, ANTES
    )
    golpe.anotar_propio(5, False, jugador, ANTES)
    await escenario.uow.golpes_de_partida.guardar(golpe)


async def _con_la_tarde(escenario):
    """Otra partida, en la franja de la tarde."""
    await escenario.con_plaza("20.0", franja=escenario.tarde)
    await escenario.con_plaza("21.0", franja=escenario.tarde)
    escenario.ahora = datetime(2030, 10, 10, 12, 0, tzinfo=UTC)
    await escenario.generar(franja=escenario.tarde)
    (tarde,) = await escenario.uow.partidas.de_la_franja(escenario.tarde.id)
    return tarde


async def _cerrada_a_mano(escenario, partida):
    """Como la deja el organizador al cerrar su franja: acabada, con o sin golpes."""
    cerrada = await escenario.uow.partidas.find_by_id(partida.id)
    golpes = await escenario.uow.golpes_de_partida.de_la_partida(partida.id)
    jugaron = cerrada.quienes_jugaron(golpes)
    cerrada.cerrar(completas=(), sin_golpes={u for u in cerrada.user_ids if u not in jugaron})
    await escenario.uow.partidas.guardar([cerrada])


async def _jugado(escenario):
    """La franja de la tarde se jugó y se cerró a mano: en el torneo hay golpes."""
    ahora = escenario.ahora
    jugada = await _con_la_tarde(escenario)
    await _con_un_golpe(escenario, jugada)
    await _cerrada_a_mano(escenario, jugada)
    escenario.ahora = ahora
    return escenario


async def _en_juego(n=2, con_la_tarde_libre=False):
    """Una partida empezada de un torneo en juego, con golpes en la tarde o en ella."""
    escenario, partida = await _partida_empezada(n=n)
    if con_la_tarde_libre:
        await _con_un_golpe(escenario, partida)
        return await _torneo(escenario), partida
    return await _torneo(await _jugado(escenario)), partida


async def _partida(n=2):
    """Una partida que no salió, de un torneo en juego: la de la tarde sí jugó."""
    escenario, partida = await _partida_sin_salir(n=n)
    return await _torneo(await _jugado(escenario)), partida


class _Buzon:
    def __init__(self):
        self.llamadas = []

    async def encola(self, avisos):
        self.llamadas.append(list(avisos))


def _cierre(escenario, ahora=PLAZO, buzon=None, fallos=None):
    return CerrarFranjasPasadasDePlazoUseCase(
        uow=escenario.uow,
        zonas=escenario.zonas,
        reloj=lambda: ahora,
        **({"buzon": buzon} if buzon else {}),
        fallos_conocidos=fallos,
    )


async def _tarjetas(escenario, partida):
    return (await escenario.uow.partidas.find_by_id(partida.id)).estados_de_tarjeta


async def _estado(escenario, partida):
    return (await escenario.uow.partidas.find_by_id(partida.id)).estado


async def test_each_open_card_ends_as_it_played():
    # Casos 1 a 5
    escenario, partida = await _en_juego(n=4)
    completa, a_medias, sin_hoyos, entregada = partida.user_ids
    await _validar(escenario, partida, completa)
    await _validar(escenario, partida, a_medias, hoyos=range(1, 10))
    await _validar(escenario, partida, entregada)
    antes = await escenario.uow.partidas.find_by_id(partida.id)
    antes.entregar(entregada)
    await escenario.uow.partidas.guardar([antes])

    resumen = await _cierre(escenario).execute()

    assert resumen == ClosedTeeWindows(windows=1, groups=1, failed=0)
    assert await _tarjetas(escenario, partida) == {
        completa: EstadoDeTarjeta.ENTREGADA,
        a_medias: EstadoDeTarjeta.RETIRADO,
        sin_hoyos: EstadoDeTarjeta.NO_PRESENTADO,
        entregada: EstadoDeTarjeta.ENTREGADA,
    }
    assert await _estado(escenario, partida) == EstadoPartida.COMPLETED


async def test_the_tournament_that_could_not_be_completed():
    # El de La Toja: todo validado y sin entregar; tras la vuelta, se puede completar (11)
    escenario, partida = await _en_juego(n=3)
    for jugador in partida.user_ids:
        await _validar(escenario, partida, jugador)
    await _cierre(escenario).execute()

    assert set((await _tarjetas(escenario, partida)).values()) == {EstadoDeTarjeta.ENTREGADA}
    # No se termina sola
    despues = await escenario.uow.competitions.find_by_id(escenario.competicion.id)
    assert despues.status is CompetitionStatus.IN_PROGRESS
    await CompleteCompetitionUseCase(escenario.uow).execute(
        CompleteCompetitionRequestDTO(competition_id=escenario.competicion.id.value),
        escenario.creador,
    )
    despues = await escenario.uow.competitions.find_by_id(escenario.competicion.id)
    assert despues.status is CompetitionStatus.COMPLETED


async def test_a_group_never_started_closes_with_everyone_absent():
    # Caso 6
    escenario, partida = await _partida(n=2)

    resumen = await _cierre(escenario).execute()

    assert resumen.groups == 1
    assert set((await _tarjetas(escenario, partida)).values()) == {EstadoDeTarjeta.NO_PRESENTADO}
    assert await _estado(escenario, partida) == EstadoPartida.COMPLETED


async def test_a_tournament_started_by_hand_where_nobody_scored_is_left_alone():
    # El organizador lo puso en juego y llovió: en juego, pero sin ninguna partida empezada
    escenario, partida = await _partida_sin_salir(n=2)
    await _torneo(escenario)

    resumen = await _cierre(escenario, PLAZO + timedelta(days=5)).execute()

    assert resumen == ClosedTeeWindows()
    assert await _estado(escenario, partida) == EstadoPartida.SCHEDULED
    assert set((await _tarjetas(escenario, partida)).values()) == {EstadoDeTarjeta.JUGANDO}


async def test_a_stroke_written_by_mistake_and_erased_is_not_proof_of_play():
    # /code-review: el hoyo borrado deja su fila, vacía; nadie ha jugado
    escenario, partida = await _partida_sin_salir(n=2)
    jugador = partida.user_ids[0]
    golpe = GolpeDePartida.crear(
        partida.id, partida.round_id, partida.competition_id, jugador, 1, ANTES
    )
    golpe.anotar_propio(5, False, jugador, ANTES)
    golpe.borrar_propio(ANTES)
    await escenario.uow.golpes_de_partida.guardar(golpe)
    await _torneo(escenario)

    resumen = await _cierre(escenario, PLAZO + timedelta(days=5)).execute()

    assert resumen == ClosedTeeWindows()
    assert await _estado(escenario, partida) == EstadoPartida.SCHEDULED


async def test_an_empty_window_closed_by_hand_is_not_proof_of_play():
    # CodeRabbit: cerrar a mano una franja vacía deja sus partidas acabadas, y eso
    # no es haber jugado; la otra franja, sin tocar, sigue como estaba
    escenario, partida = await _partida_sin_salir(n=2)
    await _cerrada_a_mano(escenario, await _con_la_tarde(escenario))
    await _torneo(escenario)

    resumen = await _cierre(escenario, PLAZO + timedelta(days=5)).execute()

    assert resumen == ClosedTeeWindows()
    assert await _estado(escenario, partida) == EstadoPartida.SCHEDULED


async def test_a_played_window_closed_by_hand_still_counts_as_played():
    # La de la tarde se jugó y se cerró a mano: su estado ya no dice «empezada»,
    # pero sus golpes sí, y la de la mañana que no salió se cierra
    escenario, partida = await _partida()

    resumen = await _cierre(escenario).execute()

    assert resumen == ClosedTeeWindows(windows=1, groups=1)
    assert await _estado(escenario, partida) == EstadoPartida.COMPLETED


async def test_someone_marked_as_having_played_counts_as_played():
    # Sin ningún golpe, pero el organizador marcó a alguien de la tarde como que jugó
    escenario, partida = await _partida_sin_salir(n=2)
    tarde = await _con_la_tarde(escenario)
    tarde.marcar_que_jugo(tarde.user_ids[0])
    await escenario.uow.partidas.guardar([tarde])
    await _cerrada_a_mano(escenario, tarde)
    await _torneo(escenario)

    resumen = await _cierre(escenario).execute()

    assert resumen.groups == 1
    assert await _estado(escenario, partida) == EstadoPartida.COMPLETED


async def test_a_finished_group_is_not_a_candidate():
    # Caso 7
    escenario, partida = await _en_juego()
    for jugador in partida.user_ids:
        await _validar(escenario, partida, jugador)
    await _cierre(escenario).execute()
    antes = await _tarjetas(escenario, partida)

    buzon = _Buzon()
    resumen = await _cierre(escenario, PLAZO + timedelta(days=3), buzon).execute()

    assert resumen == ClosedTeeWindows()
    assert await _tarjetas(escenario, partida) == antes
    assert buzon.llamadas == []


async def test_not_one_second_before():
    # Caso 8
    escenario, partida = await _en_juego()

    resumen = await _cierre(escenario, PLAZO - UN_SEGUNDO).execute()

    assert resumen == ClosedTeeWindows()
    assert await _estado(escenario, partida) == EstadoPartida.IN_PROGRESS


async def test_before_the_deadline_the_competition_is_not_even_locked(monkeypatch):
    # Casi todas las candidatas no han vencido: no se retiene su competición cada hora
    escenario, _ = await _en_juego()
    competiciones = type(escenario.uow.competitions)

    async def bloquear(self, competition_id):
        raise AssertionError("no debía bloquear la competición")

    monkeypatch.setattr(competiciones, "find_by_id_for_update", bloquear)

    assert await _cierre(escenario, PLAZO - UN_SEGUNDO).execute() == ClosedTeeWindows()


async def test_it_counts_every_group_of_the_window():
    # Cinco con plaza salen en dos partidas: una franja, dos partidas cerradas
    escenario = _Escenario()
    await escenario.guardar()
    for handicap in range(5, 0, -1):
        await escenario.con_plaza(f"{handicap}.0")
    await escenario.generar()
    partidas = await escenario.uow.partidas.de_la_franja(escenario.manana.id)
    assert len(partidas) == 2
    await _con_un_golpe(escenario, partidas[0])
    await _torneo(escenario)

    resumen = await _cierre(escenario).execute()

    assert resumen == ClosedTeeWindows(windows=1, groups=2)
    for partida in partidas:
        assert await _estado(escenario, partida) == EstadoPartida.COMPLETED


async def test_a_failure_of_a_window_no_longer_open_is_forgotten():
    # Falló en otra vuelta y ya no es candidata (cerrada a mano, borrada): no se guarda
    escenario, _ = await _en_juego()
    fallos = {RoundId.generate()}

    await _cierre(escenario, PLAZO - UN_SEGUNDO, fallos=fallos).execute()

    assert fallos == set()


async def test_a_competition_cancelled_while_waiting_for_the_lock(monkeypatch):
    # Caso 15: el estado se decide sobre lo releído con la fila bloqueada
    escenario, partida = await _en_juego()
    competiciones = type(escenario.uow.competitions)
    bloquear = competiciones.find_by_id_for_update

    async def cancelada(self, competition_id):
        competicion = await bloquear(self, competition_id)
        competicion._status = CompetitionStatus.CANCELLED
        return competicion

    monkeypatch.setattr(competiciones, "find_by_id_for_update", cancelada)

    assert await _cierre(escenario).execute() == ClosedTeeWindows()
    assert await _estado(escenario, partida) == EstadoPartida.IN_PROGRESS


async def test_a_stroke_arriving_after_the_closing_does_not_change_the_card():
    # Caso 13: como tras cerrar la franja a mano, el golpe tardío no entra
    escenario, partida = await _en_juego()
    jugador = partida.user_ids[0]
    await _validar(escenario, partida, jugador, hoyos=range(1, 10))
    await _cierre(escenario).execute()
    escenario.ahora = PLAZO + timedelta(minutes=5)

    try:
        await _anotar(escenario, partida, jugador, hoyo=10, own_score=9)
    except Exception as error:
        assert type(error).__name__ in {"TarjetaCerradaError", "PartidaNoAnotableError"}

    suyos = [
        g
        for g in await escenario.uow.golpes_de_partida.de_la_partida(partida.id)
        if g.user_id == jugador and g.apuntado
    ]
    assert sorted(g.hoyo for g in suyos) == list(range(1, 10))
    assert (await _tarjetas(escenario, partida))[jugador] == EstadoDeTarjeta.RETIRADO


@pytest.mark.parametrize(
    "hasta,estado,sale",
    [
        (date(2030, 10, 11), CompetitionStatus.IN_PROGRESS, True),
        (date(2030, 10, 30), CompetitionStatus.IN_PROGRESS, True),
        # Una jornada que aún no ha llegado
        (date(2030, 10, 10), CompetitionStatus.IN_PROGRESS, False),
        # Y lo que no está en juego: no vuelve cada hora para nada
        (date(2030, 10, 11), CompetitionStatus.CLOSED, False),
        (date(2030, 10, 11), CompetitionStatus.ACTIVE, False),
        (date(2030, 10, 11), CompetitionStatus.CANCELLED, False),
        (date(2030, 10, 11), CompetitionStatus.COMPLETED, False),
    ],
)
async def test_the_candidates_are_only_what_could_be_due(hasta, estado, sale):
    escenario, partida = await _en_juego()
    await _torneo(escenario, estado)

    candidatas = await escenario.uow.partidas.franjas_sin_acabar(hasta)

    assert candidatas == ([partida.round_id] if sale else [])


async def test_a_finished_group_or_a_deleted_window_is_no_candidate():
    escenario, partida = await _en_juego()
    acabada = await escenario.uow.partidas.find_by_id(partida.id)
    acabada.cerrar(completas=())
    await escenario.uow.partidas.guardar([acabada])
    assert await escenario.uow.partidas.franjas_sin_acabar(date(2030, 10, 11)) == []

    escenario, partida = await _en_juego()
    await escenario.uow.rounds.delete(partida.round_id)
    assert await escenario.uow.partidas.franjas_sin_acabar(date(2030, 10, 11)) == []


async def test_today_in_utc_is_not_read_yet():
    # La jornada de hoy (UTC) no ha podido vencer en ninguna zona: ni se lee la franja
    escenario, _ = await _en_juego()
    pedidas = []
    pedir = InMemoryPartidaRepository.franjas_sin_acabar

    async def espia(self, jugadas_hasta):
        pedidas.append(jugadas_hasta)
        return await pedir(self, jugadas_hasta)

    InMemoryPartidaRepository.franjas_sin_acabar = espia
    try:
        await _cierre(escenario, datetime(2030, 10, 12, 0, 30, tzinfo=UTC)).execute()
    finally:
        InMemoryPartidaRepository.franjas_sin_acabar = pedir

    assert pedidas == [date(2030, 10, 11)]


async def test_the_clock_of_the_course():
    # En Canarias la jornada acaba una hora después
    escenario, partida = await _en_juego()
    escenario.zonas.zona = "Atlantic/Canary"

    await _cierre(escenario, PLAZO).execute()
    assert await _estado(escenario, partida) == EstadoPartida.IN_PROGRESS

    await _cierre(escenario, PLAZO + timedelta(hours=1)).execute()
    assert await _estado(escenario, partida) == EstadoPartida.COMPLETED


async def test_without_a_zone_it_is_utc():
    escenario, partida = await _en_juego()
    escenario.zonas.zona = None

    await _cierre(escenario, datetime(2030, 10, 12, 23, 59, 59, tzinfo=UTC)).execute()
    assert await _estado(escenario, partida) == EstadoPartida.IN_PROGRESS

    await _cierre(escenario, datetime(2030, 10, 13, 0, 0, tzinfo=UTC)).execute()
    assert await _estado(escenario, partida) == EstadoPartida.COMPLETED


@pytest.mark.parametrize(
    "estado",
    [
        CompetitionStatus.CLOSED,
        CompetitionStatus.ACTIVE,
        CompetitionStatus.COMPLETED,
        CompetitionStatus.CANCELLED,
    ],
)
async def test_a_competition_not_in_play_is_left_alone(estado, monkeypatch):
    # Caso 9: reabierta, terminada o cancelada. Y cerrada sin que nadie haya
    # anotado nada (aplazada sin mover la fecha): quedarían todos no presentados
    escenario, partida = await _en_juego()
    await _torneo(escenario, estado)
    # Aunque la consulta la trajera: lo decide el estado leído con la fila bloqueada
    candidata = [partida.round_id]

    async def todas(self, jugadas_hasta):
        return candidata

    monkeypatch.setattr(InMemoryPartidaRepository, "franjas_sin_acabar", todas)

    resumen = await _cierre(escenario).execute()

    assert resumen == ClosedTeeWindows()
    assert await _estado(escenario, partida) == EstadoPartida.IN_PROGRESS


async def test_each_matchday_has_its_own_deadline():
    # Caso 10: la franja de la tarde se juega al día siguiente
    escenario, partida = await _en_juego(con_la_tarde_libre=True)
    await escenario.con_plaza("5.0", franja=escenario.tarde)
    await escenario.con_plaza("6.0", franja=escenario.tarde)
    escenario.tarde._round_date = date(2030, 10, 12)
    await escenario.uow.rounds.update(escenario.tarde)
    escenario.ahora = datetime(2030, 10, 10, 12, 0, tzinfo=UTC)
    await escenario.generar(franja=escenario.tarde)
    (del_sabado,) = await escenario.uow.partidas.de_la_franja(escenario.tarde.id)

    resumen = await _cierre(escenario, PLAZO).execute()

    assert resumen == ClosedTeeWindows(windows=1, groups=1)
    assert await _estado(escenario, partida) == EstadoPartida.COMPLETED
    assert await _estado(escenario, del_sabado) == EstadoPartida.SCHEDULED

    resumen = await _cierre(escenario, PLAZO + timedelta(days=1)).execute()

    assert resumen == ClosedTeeWindows(windows=1, groups=1)
    assert await _estado(escenario, del_sabado) == EstadoPartida.COMPLETED


async def _reabierta(escenario, partida, jugador, cuando):
    escenario.ahora = cuando
    await ReabrirTarjetaUseCase(
        uow=escenario.uow, zonas=escenario.zonas, reloj=lambda: escenario.ahora
    ).execute(partida.id.value, jugador.value, escenario.creador, False)


async def test_a_card_reopened_after_the_deadline_rests_a_day_and_then_closes_again():
    # Caso 12, con el margen de 24 horas: no se la cierra a media corrección
    escenario, partida = await _en_juego()
    reabierta = partida.user_ids[0]
    for jugador in partida.user_ids:
        await _validar(escenario, partida, jugador)
    await _cierre(escenario).execute()
    reapertura = PLAZO + timedelta(minutes=10)
    await _reabierta(escenario, partida, reabierta, reapertura)
    assert (await _tarjetas(escenario, partida))[reabierta] == EstadoDeTarjeta.JUGANDO

    for vuelta in (reapertura + timedelta(minutes=50), reapertura + UN_DIA - UN_SEGUNDO):
        assert await _cierre(escenario, vuelta).execute() == ClosedTeeWindows()
        assert (await _tarjetas(escenario, partida))[reabierta] == EstadoDeTarjeta.JUGANDO

    resumen = await _cierre(escenario, reapertura + UN_DIA).execute()

    assert resumen == ClosedTeeWindows(windows=1, groups=1)
    assert (await _tarjetas(escenario, partida))[reabierta] == EstadoDeTarjeta.ENTREGADA


async def test_a_hole_corrected_later_gives_another_day():
    # El margen cuenta desde lo último que se tocó, también un golpe
    escenario, partida = await _en_juego()
    corregido, otro = partida.user_ids
    await _validar(escenario, partida, corregido)
    await _validar(escenario, partida, otro)
    await _cierre(escenario).execute()
    reapertura = PLAZO + timedelta(minutes=10)
    await _reabierta(escenario, partida, corregido, reapertura)
    correccion = reapertura + timedelta(hours=20)
    (golpe,) = [
        g
        for g in await escenario.uow.golpes_de_partida.de_la_partida(partida.id)
        if g.user_id == corregido and g.hoyo == 7
    ]
    golpe.anotar_propio(6, False, escenario.creador, correccion)
    await escenario.uow.golpes_de_partida.guardar(golpe)

    # Pasado el día de la reapertura, pero no el de la corrección: a medias, sigue abierta
    assert await _cierre(escenario, reapertura + UN_DIA).execute() == ClosedTeeWindows()
    assert (await _tarjetas(escenario, partida))[corregido] == EstadoDeTarjeta.JUGANDO

    await _cierre(escenario, correccion + UN_DIA).execute()

    # Con el hoyo 7 sin coincidir, 17 validados: retirado
    assert (await _tarjetas(escenario, partida))[corregido] == EstadoDeTarjeta.RETIRADO


async def test_a_group_touched_today_does_not_hold_the_others_of_its_window():
    escenario = _Escenario()
    await escenario.guardar()
    for handicap in range(5, 0, -1):
        await escenario.con_plaza(f"{handicap}.0")
    await escenario.generar()
    tocada, otra = await escenario.uow.partidas.de_la_franja(escenario.manana.id)
    await _con_un_golpe(escenario, otra)
    await _torneo(escenario)
    escenario.ahora = PLAZO - timedelta(hours=1)
    await escenario.uow.partidas.guardar([await escenario.uow.partidas.find_by_id(tocada.id)])
    # Y un golpe suyo de hace un rato: los de otra partida no frenan a esta
    golpe = GolpeDePartida.crear(
        tocada.id, tocada.round_id, tocada.competition_id, tocada.user_ids[0], 1, escenario.ahora
    )
    golpe.anotar_propio(4, False, tocada.user_ids[0], escenario.ahora)
    await escenario.uow.golpes_de_partida.guardar(golpe)

    resumen = await _cierre(escenario).execute()

    assert resumen == ClosedTeeWindows(windows=1, groups=1)
    assert await _estado(escenario, tocada) == EstadoPartida.SCHEDULED
    assert await _estado(escenario, otra) == EstadoPartida.COMPLETED


async def test_the_organiser_closing_by_hand_does_not_wait_for_the_margin():
    escenario, partida = await _en_juego()
    escenario.ahora = PLAZO
    await escenario.uow.partidas.guardar([await escenario.uow.partidas.find_by_id(partida.id)])
    assert await _cierre(escenario, PLAZO + timedelta(hours=1)).execute() == ClosedTeeWindows()

    escenario.ahora = PLAZO + timedelta(hours=1)
    await CerrarFranjaUseCase(
        uow=escenario.uow,
        zonas=escenario.zonas,
        user_repository=escenario.usuarios,
        reloj=lambda: escenario.ahora,
    ).execute(escenario.manana.id.value, escenario.creador, False)

    assert await _estado(escenario, partida) == EstadoPartida.COMPLETED


async def test_only_the_icon_number_of_the_players_of_what_it_closes():
    # Caso 14: un aviso sin actor por jugador, una vez
    escenario, partida = await _en_juego(n=3)
    buzon = _Buzon()

    await _cierre(escenario, buzon=buzon).execute()

    (avisos,) = buzon.llamadas
    assert sorted(str(a.user_id.value) for a in avisos) == sorted(
        str(u.value) for u in partida.user_ids
    )
    assert all(a.actor_id is None for a in avisos)


async def test_the_competition_is_locked_before_its_groups(monkeypatch):
    # Caso 15: como reabrir una tarjeta o terminar la competición
    escenario, _ = await _en_juego()
    orden = []
    competiciones = type(escenario.uow.competitions)
    bloquear_competicion = competiciones.find_by_id_for_update
    bloquear_partida = InMemoryPartidaRepository.find_by_id_for_update

    async def competicion(self, competition_id):
        orden.append("competicion")
        return await bloquear_competicion(self, competition_id)

    async def partida(self, partida_id):
        orden.append("partida")
        return await bloquear_partida(self, partida_id)

    monkeypatch.setattr(competiciones, "find_by_id_for_update", competicion)
    monkeypatch.setattr(InMemoryPartidaRepository, "find_by_id_for_update", partida)

    await _cierre(escenario).execute()

    assert orden == ["competicion", "partida"]


async def test_a_matchday_moved_meanwhile_is_read_again(monkeypatch):
    # Caso 15: el organizador la movió mientras se esperaba el bloqueo
    escenario, partida = await _en_juego()
    releer = InMemoryRoundRepository.find_by_id_fresh

    async def movida(self, round_id):
        franja = await releer(self, round_id)
        franja._round_date = date(2030, 10, 20)
        return franja

    monkeypatch.setattr(InMemoryRoundRepository, "find_by_id_fresh", movida)

    resumen = await _cierre(escenario).execute()

    assert resumen == ClosedTeeWindows()
    assert await _estado(escenario, partida) == EstadoPartida.IN_PROGRESS


async def test_one_that_fails_does_not_stop_the_rest(monkeypatch, caplog):
    escenario, partida = await _en_juego(con_la_tarde_libre=True)
    await escenario.con_plaza("5.0", franja=escenario.tarde)
    await escenario.con_plaza("6.0", franja=escenario.tarde)
    escenario.ahora = datetime(2030, 10, 10, 12, 0, tzinfo=UTC)
    await escenario.generar(franja=escenario.tarde)
    (otra,) = await escenario.uow.partidas.de_la_franja(escenario.tarde.id)
    rota = partida.round_id
    leer = InMemoryRoundRepository.find_by_id

    async def falla(self, round_id):
        if round_id == rota:
            raise RuntimeError("sin base de datos")
        return await leer(self, round_id)

    monkeypatch.setattr(InMemoryRoundRepository, "find_by_id", falla)
    fallos = set()

    with caplog.at_level(logging.DEBUG):
        resumen = await _cierre(escenario, fallos=fallos).execute()

    assert resumen == ClosedTeeWindows(windows=1, groups=1, failed=1)
    assert await _estado(escenario, otra) == EstadoPartida.COMPLETED
    assert await _estado(escenario, partida) == EstadoPartida.IN_PROGRESS
    assert fallos == {rota}
    assert [r.levelname for r in caplog.records if "close the tee groups" in r.message] == ["ERROR"]

    # La segunda vez, sin repetir el error: ya está en el registro
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        await _cierre(escenario, fallos=fallos).execute()
    assert [r.levelname for r in caplog.records if "close the tee groups" in r.message] == ["DEBUG"]

    # Y cuando deja de fallar, se olvida
    monkeypatch.setattr(InMemoryRoundRepository, "find_by_id", leer)
    await _cierre(escenario, fallos=fallos).execute()
    assert fallos == set()
    assert await _estado(escenario, partida) == EstadoPartida.COMPLETED


async def test_a_window_deleted_meanwhile():
    escenario, partida = await _en_juego()
    await escenario.uow.rounds.delete(partida.round_id)

    assert await _cierre(escenario).execute() == ClosedTeeWindows()
