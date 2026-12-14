"""
Al apagar «aprobar cada entrada» (ADR-066), las solicitudes que llegaron por el enlace
entran solas, por orden de llegada y mientras quepan, con las reglas de aprobar a mano.

| Caso | Situación                                     | Resultado                               |
|------|-----------------------------------------------|-----------------------------------------|
| L1   | Más solicitudes que plazas                    | Entran las primeras en llegar; el resto |
|      |                                               | sigue pendiente                         |
| L2   | Una solicitud que no vino por el enlace       | Sigue pendiente                         |
| L3   | A una le falta el género                      | Sigue pendiente; la siguiente entra     |
| L4   | Quien apaga ya no es el organizador           | Nada                                    |
| L5   | Inscripciones cerradas (Stableford)           | Nada, sin error                         |
| L6   | Avisos                                        | «Aceptado» a cada una; el número del    |
|      |                                               | organizador, una vez; a él, ninguno más |
| L7   | Ryder con las inscripciones cerradas          | Nada: solo con el torneo abierto        |
| L8   | Bloqueado el torneo                           | Se olvida lo leído antes                |
| L9   | Solo las de ese enlace                        | Las de los otros siguen pendientes      |
| L10  | Bloqueo con el organizador / cuenta inactiva  | Sigue pendiente; la siguiente entra     |
| L11  | Auditoría                                     | Las inscripciones y usuarios que entran |
"""

import logging
from datetime import timedelta
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.invite_link_entry_dto import (
    ApproveLinkRequestsRequestDTO,
)
from src.modules.competition.application.use_cases.approve_link_requests_use_case import (
    ApproveLinkRequestsUseCase,
)
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.user.domain.value_objects.user_id import UserId
from tests.unit.modules.competition.application.use_cases.test_join_competition_by_invite_link_use_case import (
    _Escena,
)

pytestmark = pytest.mark.asyncio


class _Bloqueos:
    def __init__(self):
        self.con: dict[UserId, set[UserId]] = {}

    async def bloqueados_con(self, organizador):
        return self.con.get(organizador, set())


class _Aprobar(_Escena):
    def __init__(self):
        super().__init__()
        self.bloqueos = _Bloqueos()

    async def solicitudes(self, torneo, cuantas: int) -> list[UserId]:
        """`cuantas` solicitudes por el enlace, una detrás de otra en el tiempo."""
        quienes = [self.usuarios.alta() for _ in range(cuantas)]
        for quien in quienes:
            await self.entrar(torneo, quien, aprobar=True)
        # Su orden de llegada, al revés del de creación: el orden lo da la hora
        base = (await self.inscripcion(torneo, quienes[0])).created_at
        for i, quien in enumerate(reversed(quienes)):
            inscripcion = await self.inscripcion(torneo, quien)
            inscripcion._created_at = base + timedelta(minutes=i)
            async with self.uow:
                await self.uow.enrollments.update(inscripcion)
        return list(reversed(quienes))

    async def apagar(self, torneo, quien: UserId | None = None, enlace=None) -> int:
        self.buzon.avisos.clear()
        respuesta = await ApproveLinkRequestsUseCase(
            self.uow, self.usuarios, self.bloqueos, actividad=self.actividad, buzon=self.buzon
        ).execute(
            ApproveLinkRequestsRequestDTO(
                competition_id=torneo.value,
                organizer_id=(quien or self.creador).value,
                invite_link_id=enlace or self.enlace,
            )
        )
        return len(respuesta.user_ids)

    async def estados(self, torneo, quienes) -> list[EnrollmentStatus]:
        return [(await self.inscripcion(torneo, q)).status for q in quienes]


@pytest.fixture
def escena():
    return _Aprobar()


async def test_more_requests_than_places_the_first_to_arrive_enter(escena):
    """L1. Given 3 solicitudes por el enlace y 2 plazas / When apaga / Then las 2 primeras."""
    torneo = await escena.torneo(max_players=3)
    quienes = await escena.solicitudes(torneo, 3)

    aprobadas = await escena.apagar(torneo)

    assert aprobadas == 2
    assert await escena.estados(torneo, quienes) == [
        EnrollmentStatus.APPROVED,
        EnrollmentStatus.APPROVED,
        EnrollmentStatus.REQUESTED,
    ]


async def test_request_not_from_the_link_stays_pending(escena):
    """L2. Given una solicitud sin enlace (pedir plaza) / When apaga / Then sigue pendiente."""
    torneo = await escena.torneo()
    ana = escena.usuarios.alta()
    await escena.guarda(
        Enrollment.request(id=EnrollmentId.generate(), competition_id=torneo, user_id=ana)
    )

    assert await escena.apagar(torneo) == 0
    assert (await escena.inscripcion(torneo, ana)).status is EnrollmentStatus.REQUESTED


async def test_one_without_gender_stays_and_the_next_enters(escena):
    """L3. Given la primera sin género / When apaga / Then esa sigue; la segunda entra."""
    torneo = await escena.torneo(max_players=3)
    quienes = await escena.solicitudes(torneo, 2)
    escena.usuarios.perfiles[quienes[0]] = (None, 12.0)

    assert await escena.apagar(torneo) == 1
    assert await escena.estados(torneo, quienes) == [
        EnrollmentStatus.REQUESTED,
        EnrollmentStatus.APPROVED,
    ]


async def test_not_the_organiser_approves_nothing(escena):
    """L4. Given quien apaga ya no es el organizador / When apaga / Then nada."""
    torneo = await escena.torneo()
    quienes = await escena.solicitudes(torneo, 1)

    assert await escena.apagar(torneo, quien=escena.usuarios.alta()) == 0
    assert await escena.estados(torneo, quienes) == [EnrollmentStatus.REQUESTED]
    assert escena.buzon.avisos == []


async def test_closed_stroke_play_approves_nothing_without_error(escena):
    """L5. Given un Stableford con las inscripciones cerradas / When apaga / Then nada."""
    torneo = await escena.torneo(tipo="STABLEFORD")
    quienes = await escena.solicitudes(torneo, 1)
    async with escena.uow:
        competicion = await escena.uow.competitions.find_by_id(torneo)
        competicion.close_enrollments()
        await escena.uow.competitions.update(competicion)

    assert await escena.apagar(torneo) == 0
    assert await escena.estados(torneo, quienes) == [EnrollmentStatus.REQUESTED]


async def test_each_one_gets_accepted_and_the_organiser_only_his_number(escena):
    """
    L6. Given 2 solicitudes por el enlace
    When: apaga
    Then: «aceptado» a cada una (como al aprobarla a mano), el número del organizador una
          vez, y nada más: sin una alerta por persona
    """
    torneo = await escena.torneo()
    quienes = await escena.solicitudes(torneo, 2)
    escena.actividad.reset_mock()

    await escena.apagar(torneo)

    llamadas = escena.actividad.method_calls
    aceptadas = [c for c in llamadas if c[0] == "enrolled"]
    assert [(c.args[1].user_id, c.args[2]) for c in aceptadas] == [(q, True) for q in quienes]
    assert {c[0] for c in llamadas} <= {"enrolled", "invitations_closed", "invitations_no_place"}
    assert [(a.user_id, a.kind.value) for a in escena.buzon.avisos] == [(escena.creador, "BADGE")]


async def test_closed_ryder_cup_approves_nothing(escena):
    """
    L7. Given una Ryder con las inscripciones cerradas (a mano se podría aprobar)
    When: apaga
    Then: nada: en bloque solo con el torneo abierto al enlace
    """
    torneo = await escena.torneo()
    quienes = await escena.solicitudes(torneo, 1)
    async with escena.uow:
        competicion = await escena.uow.competitions.find_by_id(torneo)
        competicion.close_enrollments()
        await escena.uow.competitions.update(competicion)

    assert await escena.apagar(torneo) == 0
    assert await escena.estados(torneo, quienes) == [EnrollmentStatus.REQUESTED]


async def test_forgets_what_was_read_once_the_tournament_is_locked(escena, monkeypatch):
    """L8. Given el torneo / When apaga / Then con el torneo bloqueado olvida lo leído antes."""
    torneo = await escena.torneo()
    await escena.solicitudes(torneo, 1)
    pasos: list[str] = []
    bloquea = escena.uow.competitions.find_by_id_for_update

    async def bloqueado(competition_id):
        pasos.append("bloquea")
        return await bloquea(competition_id)

    monkeypatch.setattr(escena.uow.competitions, "find_by_id_for_update", bloqueado)
    monkeypatch.setattr(escena.uow, "olvidar_lo_leido", lambda: pasos.append("olvida"))

    await escena.apagar(torneo)

    assert pasos[:2] == ["bloquea", "olvida"]


async def test_only_the_requests_of_that_link(escena):
    """
    L9. Given dos solicitudes por el enlace y otra por un enlace anterior
    When: se apaga en el anterior (anulado)
    Then: entra solo la suya; las otras siguen pendientes
    """
    torneo = await escena.torneo()
    quienes = await escena.solicitudes(torneo, 2)
    otro = escena.enlace
    escena.enlace = uuid4()
    (del_anterior,) = await escena.solicitudes(torneo, 1)

    assert await escena.apagar(torneo, enlace=escena.enlace) == 1
    assert await escena.estados(torneo, [*quienes, del_anterior]) == [
        EnrollmentStatus.REQUESTED,
        EnrollmentStatus.REQUESTED,
        EnrollmentStatus.APPROVED,
    ]
    assert otro != escena.enlace


@pytest.mark.parametrize("motivo", ["bloqueo", "inactiva"])
async def test_blocked_or_inactive_stays_and_the_next_enters(escena, motivo):
    """
    L10. Given la primera con un bloqueo con el organizador (en cualquier sentido) o con su
         cuenta desactivada
    When: apaga
    Then: esa sigue pendiente; la siguiente entra
    """
    torneo = await escena.torneo(max_players=3)
    quienes = await escena.solicitudes(torneo, 2)
    if motivo == "bloqueo":
        escena.bloqueos.con[escena.creador] = {quienes[0]}
    else:
        escena.usuarios.inactivos.add(quienes[0])

    assert await escena.apagar(torneo) == 1
    assert await escena.estados(torneo, quienes) == [
        EnrollmentStatus.REQUESTED,
        EnrollmentStatus.APPROVED,
    ]


async def test_audits_who_entered(escena, caplog):
    """L11. Given 2 por el enlace / When apaga / Then la auditoría con sus inscripciones e ids."""
    torneo = await escena.torneo()
    quienes = await escena.solicitudes(torneo, 2)

    with caplog.at_level(logging.INFO):
        await escena.apagar(torneo)

    inscripciones = [(await escena.inscripcion(torneo, q)).id.value for q in quienes]
    for dato in [*inscripciones, *(q.value for q in quienes), escena.enlace]:
        assert str(dato) in caplog.text
