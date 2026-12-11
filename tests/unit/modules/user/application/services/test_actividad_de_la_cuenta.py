"""
Qué impide borrar una cuenta todavía (ActividadDeLaCuenta, 2 dic 2026, ADR-059).

Con los repositorios en memoria de competición y partidas rápidas, que miran el estado
como las consultas de SQL.

| Caso | Situación                                                         | Resultado               |
|------|-------------------------------------------------------------------|-------------------------|
| A1   | sin nada                                                          | nada la retiene         |
| A2   | torneos y partidas acabados o cancelados (inscrito, creador, ...) | nada la retiene         |
| B1   | inscripción aprobada / pedida / invitada en uno vivo              | enrolled/requested/invited |
| B1   | inscripción final (rechazada, cancelada, retirada) en uno vivo    | nada                    |
| B2   | organizador, capitán o subcapitán de uno vivo                     | su papel                |
| B3   | creador o jugador de una partida rápida sin terminar              | quick_match, su papel y cuándo se juega (ISO con zona) |
| B4   | emparejado en un partido de uno vivo                              | competition / paired    |
| B5   | varios papeles en el mismo torneo                                 | uno, el más alto        |
| T1   | leída en la transacción abierta                                   | no abre ni cierra UoW   |
"""

from dataclasses import replace
from datetime import UTC, date
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_name import CompetitionName
from src.modules.competition.domain.value_objects.date_range import DateRange
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.location import Location
from src.modules.competition.domain.value_objects.match_player import MatchPlayer
from src.modules.competition.domain.value_objects.session_type import SessionType
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as InMemoryCompetitionUnitOfWork,
)
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.infrastructure.persistence.in_memory.in_memory_quick_match_unit_of_work import (
    InMemoryQuickMatchUnitOfWork,
)
from src.modules.user.application.services.actividad_de_la_cuenta import (
    PRIORIDAD_DE_LOS_PAPELES,
    ActividadDeLaCuenta,
)
from src.modules.user.domain.value_objects.account_blocker import (
    AccountBlocker,
    BlockerRole,
    BlockerType,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.country_code import CountryCode
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.play_mode import PlayMode

pytestmark = pytest.mark.asyncio

VIVOS = ["DRAFT", "ACTIVE", "CLOSED", "IN_PROGRESS"]
ACABADOS = ["COMPLETED", "CANCELLED"]


class _Escenario:
    """Las dos unidades de trabajo en memoria, la regla y la cuenta que se quiere borrar."""

    def __init__(self) -> None:
        self.competiciones = InMemoryCompetitionUnitOfWork()
        self.partidas = InMemoryQuickMatchUnitOfWork()
        self.actividad = ActividadDeLaCuenta(self.competiciones, self.partidas)
        self.yo = UserId.generate()

    async def retiene(self) -> list[AccountBlocker]:
        return await self.actividad.lo_que_la_retiene(self.yo)

    async def competicion(self, estado: str, creador: UserId | None = None) -> Competition:
        competicion = Competition.create(
            id=CompetitionId(uuid4()),
            creator_id=creador or UserId.generate(),
            name=CompetitionName(f"Copa {uuid4().hex[:6]}"),
            dates=DateRange(start_date=date(2026, 6, 1), end_date=date(2026, 6, 3)),
            location=Location(main_country=CountryCode("ES")),
            play_mode=PlayMode.SCRATCH,
            team_1_name="A",
            team_2_name="B",
        )
        _lleva_a(competicion, estado)
        async with self.competiciones:
            await self.competiciones.competitions.add(competicion)
        return competicion

    async def inscripcion(self, competicion: Competition, estado: str) -> None:
        enrollment = _inscripcion(competicion.id, self.yo, estado)
        async with self.competiciones:
            await self.competiciones.enrollments.add(enrollment)

    async def partido(self, competicion: Competition) -> None:
        ronda = Round.create(
            competition_id=competicion.id,
            golf_course_id=GolfCourseId(uuid4()),
            round_date=date(2026, 6, 1),
            session_type=SessionType.MORNING,
            match_format=MatchFormat.SINGLES,
        )
        async with self.competiciones:
            await self.competiciones.rounds.add(ronda)
            await self.competiciones.matches.add(
                Match.create(
                    round_id=ronda.id,
                    match_number=1,
                    team_a_players=[_jugador(self.yo)],
                    team_b_players=[_jugador(UserId.generate())],
                )
            )

    async def partida_rapida(self, estado: str, creador: bool) -> QuickMatch:
        otro = UserId.generate()
        partida = QuickMatch.create(
            id=QuickMatchId.generate(),
            creator_id=self.yo if creador else otro,
            golf_course_id=GolfCourseId(uuid4()),
            match_format=MatchFormat.SINGLES,
        )
        partida.add_participant(QuickMatchParticipant.for_user(otro if creador else self.yo))
        if estado in ("IN_PROGRESS", "COMPLETED"):
            partida.start(scorer_ids=[partida.participants[0].participant_id])
        if estado == "COMPLETED":
            partida.complete()
        if estado == "CANCELLED":
            partida.cancel()
        async with self.partidas:
            await self.partidas.quick_matches.add(partida)
        return partida


def _lleva_a(competicion: Competition, estado: str) -> None:
    if estado == "DRAFT":
        return
    if estado == "CANCELLED":
        competicion.cancel()
        return
    competicion.activate()
    if estado == "ACTIVE":
        return
    competicion.close_enrollments()
    if estado == "CLOSED":
        return
    competicion.start()
    if estado == "COMPLETED":
        competicion.complete()


def _inscripcion(competition_id: CompetitionId, user_id: UserId, estado: str) -> Enrollment:
    if estado == "INVITED":
        return Enrollment.invite(EnrollmentId.generate(), competition_id, user_id)
    if estado in ("REQUESTED", "REJECTED", "CANCELLED"):
        enrollment = Enrollment.request(EnrollmentId.generate(), competition_id, user_id)
        if estado == "REJECTED":
            enrollment.reject()
        if estado == "CANCELLED":
            enrollment.cancel()
        return enrollment
    enrollment = Enrollment.direct_enroll(
        id=EnrollmentId.generate(), competition_id=competition_id, user_id=user_id
    )
    if estado == "WITHDRAWN":
        enrollment.withdraw()
    return enrollment


def _jugador(user_id: UserId) -> MatchPlayer:
    return MatchPlayer.create(
        user_id=user_id,
        playing_handicap=0,
        tee_color=TeeColor.YELLOW,
        strokes_received=[],
        tee_gender=Gender.MALE,
    )


# --- A1 / A2 ----------------------------------------------------------------------------


async def test_leer_lo_que_retiene_una_cuenta_sin_nada_no_da_nada():
    """
    Given: Una cuenta sin torneos ni partidas
    When: Se mira lo que la retiene
    Then: Nada: se puede borrar
    """
    assert await _Escenario().retiene() == []


@pytest.mark.parametrize("estado", ACABADOS)
async def test_leer_lo_que_retiene_con_todo_acabado_no_da_nada(estado):
    """
    Given: Un torneo acabado o cancelado que creó, en el que estuvo inscrito y emparejado,
           y partidas rápidas suyas terminadas o canceladas, creadas y como jugador
    When: Se mira lo que la retiene
    Then: Nada: lo terminado se queda a nombre de «Jugador eliminado»
    """
    e = _Escenario()
    competicion = await e.competicion("IN_PROGRESS", creador=e.yo)
    await e.inscripcion(competicion, "APPROVED")
    await e.partido(competicion)
    competicion.complete() if estado == "COMPLETED" else competicion.cancel()
    await e.partida_rapida(estado, creador=True)
    await e.partida_rapida(estado, creador=False)

    assert await e.retiene() == []


# --- B1 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("competicion_en", VIVOS)
@pytest.mark.parametrize(
    ("inscripcion", "papel"),
    [
        ("APPROVED", BlockerRole.ENROLLED),
        ("INVITED", BlockerRole.INVITED),
    ],
)
async def test_leer_lo_que_retiene_con_una_inscripcion_viva_da_el_torneo(
    competicion_en, inscripcion, papel
):
    """
    Given: Una inscripción aprobada o invitada sin responder en un torneo vivo
    When: Se mira lo que la retiene
    Then: Ese torneo, con su id, su nombre y su papel: «enrolled» o «invited» (revisión
          del 2 dic 2026). Una pedida ya no la retiene: se retira sola (11 dic 2026)
    """
    e = _Escenario()
    competicion = await e.competicion(competicion_en)
    await e.inscripcion(competicion, inscripcion)

    assert await e.retiene() == [
        AccountBlocker(
            BlockerType.COMPETITION,
            str(competicion.id.value),
            competicion.name.value,
            papel,
        )
    ]


@pytest.mark.parametrize("inscripcion", ["REQUESTED", "INVITED", "APPROVED"])
@pytest.mark.parametrize("competicion_en", ACABADOS)
async def test_leer_lo_que_retiene_con_la_inscripcion_en_uno_acabado_no_da_nada(
    competicion_en, inscripcion
):
    """
    Given: Una inscripción no final en un torneo terminado o cancelado
    When: Se mira lo que la retiene
    Then: Nada
    """
    e = _Escenario()
    competicion = await e.competicion("ACTIVE" if competicion_en == "CANCELLED" else "IN_PROGRESS")
    await e.inscripcion(competicion, inscripcion)
    competicion.complete() if competicion_en == "COMPLETED" else competicion.cancel()

    assert await e.retiene() == []


@pytest.mark.parametrize("inscripcion", ["REJECTED", "CANCELLED", "WITHDRAWN"])
async def test_leer_lo_que_retiene_con_una_inscripcion_final_en_uno_vivo_no_da_nada(
    inscripcion,
):
    """
    Given: Una inscripción rechazada, cancelada o retirada en un torneo en curso
    When: Se mira lo que la retiene
    Then: Nada: ya no está en él
    """
    e = _Escenario()
    competicion = await e.competicion("IN_PROGRESS")
    await e.inscripcion(competicion, inscripcion)

    assert await e.retiene() == []


# --- B2 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("competicion_en", VIVOS)
async def test_leer_lo_que_retiene_siendo_organizador_de_uno_vivo_da_organizer(competicion_en):
    """
    Given: Un torneo sin terminar creado por la cuenta
    When: Se mira lo que la retiene
    Then: Ese torneo con el papel «organizer»
    """
    e = _Escenario()
    competicion = await e.competicion(competicion_en, creador=e.yo)

    [bloqueo] = await e.retiene()

    assert (bloqueo.type, bloqueo.id, bloqueo.role) == (
        BlockerType.COMPETITION,
        str(competicion.id.value),
        BlockerRole.ORGANIZER,
    )
    assert bloqueo.name == competicion.name.value


@pytest.mark.parametrize("vivo", [True, False])
async def test_leer_lo_que_retiene_siendo_capitan_o_subcapitan_da_su_papel(vivo):
    """
    Given: Un torneo con la cuenta de capitana del equipo A y otra de subcapitana del B
           (sin inscripción en la memoria, para mirar solo el papel), en curso o acabado
    When: Se mira lo que retiene a cada una
    Then: En curso, el torneo con «captain» y con «vice_captain»; acabado, nada
    """
    e = _Escenario()
    competicion = await e.competicion("ACTIVE")
    otro_capitan, sub = UserId.generate(), UserId.generate()
    competicion.name_captains(e.yo, otro_capitan, {e.yo, otro_capitan}, has_teams=False)
    # Sin equipos repartidos no se nombra subcapitán: se pone tal cual en su Value Object
    competicion._ryder_cup = replace(competicion.require_ryder_cup(), team_b_vice_captain_id=sub)
    if not vivo:
        competicion.start()
        competicion.complete()

    capitan = await e.retiene()
    subcapitan = await e.actividad.lo_que_la_retiene(sub)

    if vivo:
        assert [b.role for b in capitan] == [BlockerRole.CAPTAIN]
        assert [b.role for b in subcapitan] == [BlockerRole.VICE_CAPTAIN]
    else:
        assert capitan == [] and subcapitan == []


# --- B3 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("estado", ["PENDING", "IN_PROGRESS"])
@pytest.mark.parametrize(("creador", "papel"), [(True, "creator"), (False, "player")])
async def test_leer_lo_que_retiene_con_una_partida_rapida_sin_terminar_la_da(
    estado, creador, papel
):
    """
    Given: Una partida rápida pendiente o en juego que creó o en la que juega
    When: Se mira lo que la retiene
    Then: Esa partida, con su id, cuándo se juega (ISO con su zona, UTC: la app lo pinta
          en la hora de quien mira; sin nombres de nadie) y su papel
    """
    e = _Escenario()
    partida = await e.partida_rapida(estado, creador=creador)

    assert await e.retiene() == [
        AccountBlocker(
            BlockerType.QUICK_MATCH,
            str(partida.id.value),
            partida.played_at.replace(tzinfo=UTC).isoformat(),
            BlockerRole(papel),
        )
    ]


# --- B4 ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("competicion_en", "retiene"), [("IN_PROGRESS", True), ("CANCELLED", False)]
)
async def test_leer_lo_que_retiene_emparejado_sin_inscripcion_da_paired(competicion_en, retiene):
    """
    Given: Un partido con la cuenta en un torneo en curso o cancelado, sin inscripción
    When: Se mira lo que la retiene
    Then: En curso, el torneo con «paired»; cancelado, nada
    """
    e = _Escenario()
    competicion = await e.competicion("IN_PROGRESS")
    await e.partido(competicion)
    if competicion_en == "CANCELLED":
        competicion.cancel()

    roles = [b.role for b in await e.retiene()]

    assert roles == ([BlockerRole.PAIRED] if retiene else [])


@pytest.mark.parametrize(
    ("papeles", "queda"),
    [
        (("organizador", "inscrito"), BlockerRole.ORGANIZER),
        (("organizador", "capitan", "inscrito", "emparejado"), BlockerRole.ORGANIZER),
        (("capitan", "inscrito", "emparejado"), BlockerRole.CAPTAIN),
        (("subcapitan", "inscrito"), BlockerRole.VICE_CAPTAIN),
        (("capitan", "subcapitan"), BlockerRole.CAPTAIN),
        (("inscrito", "emparejado"), BlockerRole.PAIRED),
        (("pedida", "emparejado"), BlockerRole.PAIRED),
        (("organizador", "invitada"), BlockerRole.ORGANIZER),
        (("capitan", "pedida"), BlockerRole.CAPTAIN),
    ],
)
async def test_leer_lo_que_retiene_con_varios_papeles_da_uno_por_torneo_el_mas_alto(papeles, queda):
    """
    Given: Una cuenta con varios papeles en el mismo torneo vivo (el organizador está
           además inscrito, como al crearlo; un capitán, inscrito y emparejado...)
    When: Se mira lo que la retiene
    Then: Una sola entrada para ese torneo, con el papel más alto: organizer > captain >
          vice_captain > paired > enrolled > requested > invited (2 dic 2026)
    """
    e = _Escenario()
    competicion = await e.competicion("ACTIVE", creador=e.yo if "organizador" in papeles else None)
    otro = UserId.generate()
    if "capitan" in papeles:
        competicion.name_captains(e.yo, otro, {e.yo, otro}, has_teams=False)
    if "subcapitan" in papeles:
        # Sin equipos repartidos no se nombra subcapitán: se pone en su Value Object
        competicion._ryder_cup = replace(
            competicion.require_ryder_cup(), team_b_vice_captain_id=e.yo
        )
    for papel, estado in (
        ("inscrito", "APPROVED"),
        ("pedida", "REQUESTED"),
        ("invitada", "INVITED"),
    ):
        if papel in papeles:
            await e.inscripcion(competicion, estado)
    if "emparejado" in papeles:
        await e.partido(competicion)

    retiene = await e.retiene()

    assert [(b.id, b.role) for b in retiene] == [(str(competicion.id.value), queda)]


def test_el_orden_de_los_papeles_de_un_torneo_es_el_decidido():
    """
    Given: La prioridad con la que se elige el papel de un torneo
    When: Se mira
    Then: organizer > captain > vice_captain > paired > enrolled > invited (una pedida
          ya no retiene: se retira sola al borrar, 11 dic 2026)
    """
    assert PRIORIDAD_DE_LOS_PAPELES == (
        BlockerRole.ORGANIZER,
        BlockerRole.CAPTAIN,
        BlockerRole.VICE_CAPTAIN,
        BlockerRole.PAIRED,
        BlockerRole.ENROLLED,
        BlockerRole.INVITED,
    )


# --- T1 ---------------------------------------------------------------------------------


async def test_leer_en_la_transaccion_abierta_no_abre_ni_cierra_ninguna():
    """
    Given: Las dos unidades de trabajo
    When: Se mira lo que la retiene dentro de la transacción de quien llama
    Then: No se entra en ninguna: entrar confirmaría la transacción y soltaría el bloqueo
          de la fila del usuario
    """

    def _uow(**repos):
        uow = MagicMock()
        uow.__aenter__ = AsyncMock(return_value=uow)
        uow.__aexit__ = AsyncMock(return_value=False)
        for nombre, metodos in repos.items():
            repo = MagicMock()
            for metodo in metodos:
                setattr(repo, metodo, AsyncMock(return_value=[]))
            setattr(uow, nombre, repo)
        return uow

    competition = _uow(
        competitions=["find_unfinished_run_by", "find_by_ids"],
        enrollments=["find_open_enrollments_in_unfinished_competitions"],
        matches=["find_unfinished_competitions_with_player"],
    )
    quick = _uow(quick_matches=["find_unfinished_with_user"])

    await ActividadDeLaCuenta(competition, quick).lo_que_la_retiene(UserId.generate())

    for uow in (competition, quick):
        uow.__aenter__.assert_not_awaited()
        uow.__aexit__.assert_not_awaited()


# --- B6 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("competicion_en", VIVOS)
async def test_una_solicitud_pendiente_no_retiene_la_cuenta(competicion_en):
    """
    B6. Given: Una solicitud pendiente (REQUESTED) en un torneo vivo
    When: Se mira lo que la retiene
    Then: Nada: al borrar la cuenta se retira sola (decisión del dueño, 11 dic 2026)
    """
    e = _Escenario()
    await e.inscripcion(await e.competicion(competicion_en), "REQUESTED")

    assert await e.retiene() == []


async def test_retirar_sus_solicitudes_cancela_las_pendientes_de_los_vivos():
    """
    B7. Given: Solicitudes pendientes en dos torneos vivos (lo que la retiene ya se miró:
        nada; las de uno terminado ni salen)
    When: Se retiran sus solicitudes
    Then: Las dos, canceladas
    """
    e = _Escenario()
    vivos = [await e.competicion("ACTIVE"), await e.competicion("CLOSED")]
    for competicion in vivos:
        await e.inscripcion(competicion, "REQUESTED")

    async with e.competiciones:
        retiradas = await e.actividad.retira_sus_solicitudes(e.yo)
        estados = [
            (await e.competiciones.enrollments.find_by_user_and_competition(e.yo, c.id)).status
            for c in vivos
        ]

    assert retiradas == 2
    assert [estado.value for estado in estados] == ["CANCELLED", "CANCELLED"]


@pytest.mark.parametrize("estado", ["APPROVED", "INVITED"])
async def test_retirar_con_una_inscripcion_que_retiene_lo_dice(estado):
    """
    B10. Given: Una inscripción aprobada o invitada en uno vivo, aparecida después de mirar
         lo que la retiene (la aprobaron o la invitaron a la vez)
    When: Se retiran sus solicitudes
    Then: SolicitudYaNoPendienteError: quien borra vuelve a mirar lo que la retiene
    """
    from src.modules.user.application.services.actividad_de_la_cuenta import (
        SolicitudYaNoPendienteError,
    )

    e = _Escenario()
    await e.inscripcion(await e.competicion("ACTIVE"), estado)

    with pytest.raises(SolicitudYaNoPendienteError):
        async with e.competiciones:
            await e.actividad.retira_sus_solicitudes(e.yo)


class _Buzon:
    def __init__(self):
        self.avisos: list = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)
        return len(avisos)

    async def traslada_origenes(self, de_a):
        return None


async def test_retirar_sus_solicitudes_refresca_el_numero_de_quien_organiza():
    """
    B8. Given: Su solicitud pendiente en un torneo vivo de Luis
    When: Se retiran sus solicitudes
    Then: El número del icono de Luis, encolado una vez (una solicitud menos por decidir)
    """
    e = _Escenario()
    buzon = _Buzon()
    e.actividad = ActividadDeLaCuenta(e.competiciones, e.partidas, buzon=buzon)
    luis = UserId.generate()
    competicion = await e.competicion("ACTIVE", creador=luis)
    await e.inscripcion(competicion, "REQUESTED")

    async with e.competiciones:
        await e.actividad.retira_sus_solicitudes(e.yo)

    assert [(a.user_id, a.kind.value) for a in buzon.avisos] == [(luis, "BADGE")]


async def test_retirar_una_solicitud_que_ya_no_esta_pendiente_lo_dice():
    """
    B9. Given: Su solicitud pendiente, que se aprueba justo antes de bloquear su fila
    When: Se retiran sus solicitudes
    Then: SolicitudYaNoPendienteError: quien borra vuelve a mirar lo que la retiene
    """
    from src.modules.user.application.services.actividad_de_la_cuenta import (
        SolicitudYaNoPendienteError,
    )

    e = _Escenario()
    competicion = await e.competicion("ACTIVE")
    await e.inscripcion(competicion, "REQUESTED")
    original = e.competiciones.enrollments.find_by_id_for_update

    async def aprobada_mientras(enrollment_id):
        inscripcion = await original(enrollment_id)
        inscripcion.approve()
        return inscripcion

    e.competiciones.enrollments.find_by_id_for_update = aprobada_mientras

    with pytest.raises(SolicitudYaNoPendienteError):
        async with e.competiciones:
            await e.actividad.retira_sus_solicitudes(e.yo)


@pytest.mark.parametrize("cerrada", ["reject", "cancel"])
async def test_retirar_una_solicitud_cerrada_mientras_se_salta(cerrada):
    """
    B11. Given: Su solicitud pendiente, que se rechaza o se cancela justo antes de bloquear
         su fila
    When: Se retiran sus solicitudes
    Then: Se salta (ya no la retiene) y no se dice nada: 0 retiradas
    """
    e = _Escenario()
    await e.inscripcion(await e.competicion("ACTIVE"), "REQUESTED")
    original = e.competiciones.enrollments.find_by_id_for_update

    async def cerrada_mientras(enrollment_id):
        inscripcion = await original(enrollment_id)
        getattr(inscripcion, cerrada)()
        return inscripcion

    e.competiciones.enrollments.find_by_id_for_update = cerrada_mientras

    async with e.competiciones:
        assert await e.actividad.retira_sus_solicitudes(e.yo) == 0


async def test_retirar_sigue_con_las_demas_y_lo_cuenta_aunque_una_cambie():
    """
    B12. Given: Su solicitud pendiente en el torneo de Luis y, en otro, una inscripción ya
         aprobada (aparecida después de mirar lo que la retiene)
    When: Se retiran sus solicitudes
    Then: La de Luis, retirada y su número encolado igualmente; el error lo dice al final,
          con cuántas se retiraron (quien borra no tiene que volver a pasar)
    """
    from src.modules.user.application.services.actividad_de_la_cuenta import (
        SolicitudYaNoPendienteError,
    )

    e = _Escenario()
    buzon = _Buzon()
    e.actividad = ActividadDeLaCuenta(e.competiciones, e.partidas, buzon=buzon)
    luis = UserId.generate()
    await e.inscripcion(await e.competicion("ACTIVE"), "APPROVED")
    await e.inscripcion(await e.competicion("ACTIVE", creador=luis), "REQUESTED")

    with pytest.raises(SolicitudYaNoPendienteError) as error:
        async with e.competiciones:
            await e.actividad.retira_sus_solicitudes(e.yo)

    assert error.value.retiradas == 1
    assert [a.user_id for a in buzon.avisos] == [luis]
