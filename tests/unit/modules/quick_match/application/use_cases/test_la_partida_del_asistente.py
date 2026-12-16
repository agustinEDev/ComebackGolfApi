"""
La partida que el asistente guarda sin empezar para invitar por WhatsApp (ADR-067, revisión
del 15 dic 2026).

| Caso | Situación                                          | Resultado                              |
|------|----------------------------------------------------|----------------------------------------|
| G1   | Crearla con el id de la web; reintentarlo          | La misma: `created` y luego no; otro   |
|      |                                                    | creador con ese id, QuickMatchIdTaken  |
| G2   | La del asistente (marcada al crearla), sin empezar;| No sale en «Mis partidas» de nadie     |
|      | y ya empezada                                      | hasta empezar; empezada, sí            |
| G3   | Confirmar un sitio con equipo en una sin equipos   | InvalidTeamAssignmentViolation         |
| G4   | Preparar un sitio con el id de una cuenta          | DuplicateParticipantViolation          |
| G5   | Preparar un sitio en una pendiente antigua (no del | NotFromWizardError (409), sin tocarla  |
|      | asistente)                                         |                                        |
| G6   | Un reintento tardío de preparar un sitio ya quitado| La partida, sin tocarla: no revive     |
|      | (formulario cerrado) o ya ocupado                  |                                        |
| G7   | Dos crean a la vez con el mismo id de la web       | La segunda, la misma (`created` false) |
| G8   | Falla al guardar por otra cosa                     | El error sigue su camino               |
| G9   | Confirmar un sitio en una pendiente antigua        | NotFromWizardError                     |
| G10  | Añadir a un amigo (o iniciar con él) con un bloqueo| PlayersBlockedError, sin añadirlo; sin |
|      | con quien ya entró por su enlace                   | bloqueo, entra                         |
| G11  | Juan ocupó el sitio con su enlace                  | El creador ve el id del sitio en su    |
|      |                                                    | fila (`slot_id`); Juan y los demás, no |
| G12  | Juan entró antes de «Confirmar e iniciar», que no  | Queda de anotador de sí mismo          |
|      | le cuenta entre los anotadores                     |                                        |
| G13  | Ana libera a Juan del sitio (en juego)             | Ana ve el sitio libre con `released`;  |
|      |                                                    | Juan y otro que mire, false            |
| G14  | Bea ocupa el sitio liberado                        | Sin marca: `released` false            |
| G15  | Antes de empezar: un sitio que nadie ocupó; otro   | Para Ana, false el que nadie ocupó;    |
|      | del que Ana quitó a Juan; otro del que Luis se fue | true los otros dos (otro enlace)       |
| G16  | El sitio liberado, con la partida cancelada o      | `released` false también para Ana: ya  |
|      | terminada hace más de 48 h                         | no se puede ocupar (dentro, true)      |
"""

from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.dto.quick_match_dto import (
    CreateQuickMatchRequestDTO,
    PrepareSlotRequestDTO,
)
from src.modules.quick_match.application.exceptions import QuickMatchIdTakenError
from src.modules.quick_match.application.use_cases.create_quick_match_use_case import (
    CreateQuickMatchUseCase,
)
from src.modules.quick_match.application.use_cases.list_my_quick_matches_use_case import (
    ListMyQuickMatchesUseCase,
)
from src.modules.quick_match.application.use_cases.prepare_slot_use_case import (
    PrepareSlotUseCase,
)
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    DuplicateParticipantViolation,
    InvalidTeamAssignmentViolation,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from tests.unit.modules.quick_match.conftest import create_golf_course, create_user

pytestmark = pytest.mark.asyncio


def _crea(qm_uow, golf_course_uow, user_uow, quien, campo, **mas):
    return CreateQuickMatchUseCase(qm_uow, golf_course_uow, user_uow).execute(
        CreateQuickMatchRequestDTO(
            creator_id=quien.id.value,
            golf_course_id=campo.id.value,
            scoring_format="STABLEFORD",
            **mas,
        )
    )


async def test_create_with_web_id_retry_same_match(qm_uow, golf_course_uow, user_uow):
    """
    G1. Given el id que genera la web
    When: Ana crea la partida con él, lo reintenta, y Bea lo usa
    Then: la primera, `created`; el reintento, la misma sin crear otra; Bea, QuickMatchIdTaken
    """
    ana = await create_user(user_uow, "g1a@test.com")
    bea = await create_user(user_uow, "g1b@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    web = uuid4()

    primera = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, quick_match_id=web)
    otra_vez = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, quick_match_id=web)
    with pytest.raises(QuickMatchIdTakenError):
        await _crea(qm_uow, golf_course_uow, user_uow, bea, campo, quick_match_id=web)

    assert (primera.created, primera.quick_match.id) == (True, web)
    assert (otra_vez.created, otra_vez.quick_match.id) == (False, web)
    async with qm_uow:
        assert len(await qm_uow.quick_matches.list_open()) == 1


async def test_list_mine_wizard_pending_hidden_until_started(qm_uow, golf_course_uow, user_uow):
    """
    G2. Given una partida de Ana sin empezar del asistente (marcada al crearla) y otra sin
        empezar de otra vía
    When: Ana mira «Mis partidas», antes y después de empezar la del asistente
    Then: antes solo sale la otra; empezada, las dos
    """
    ana = await create_user(user_uow, "g2@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    asistente = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, from_wizard=True)
    otra = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo)
    listar = ListMyQuickMatchesUseCase(qm_uow, user_uow)

    antes = await listar.execute(str(ana.id.value))
    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(QuickMatchId(asistente.quick_match.id))
        guardada.start([guardada.creator_participant_id])
        await qm_uow.quick_matches.update(guardada)
    despues = await listar.execute(str(ana.id.value))

    assert [q.id for q in antes.quick_matches] == [otra.quick_match.id]
    assert antes.total_count == 1
    assert {q.id for q in despues.quick_matches} == {
        otra.quick_match.id,
        asistente.quick_match.id,
    }


async def test_confirm_slot_team_in_format_without_teams_raises(qm_uow, golf_course_uow, user_uow):
    """
    G3. Given un sitio preparado en una partida sin equipos (Stableford)
    When: se confirma con equipo
    Then: InvalidTeamAssignmentViolation, como al añadir a alguien
    """
    ana = await create_user(user_uow, "g3@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    creada = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo)
    async with qm_uow:
        partida = await qm_uow.quick_matches.find_by_id(QuickMatchId(creada.quick_match.id))
    sitio = ParticipantId(uuid4())
    partida.prepare_slot(sitio)

    with pytest.raises(InvalidTeamAssignmentViolation):
        partida.confirm_slot(sitio, "Juan", None, TeeColor.WHITE, None, team="A")


async def test_prepare_slot_with_account_id_raises(qm_uow, golf_course_uow, user_uow):
    """
    G4. Given la partida de Ana y la cuenta de Bea
    When: se prepara un sitio con el id de la cuenta de Bea
    Then: DuplicateParticipantViolation (409): ese id es el de su participante si entra
    """
    ana = await create_user(user_uow, "g4a@test.com")
    bea = await create_user(user_uow, "g4b@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    creada = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, from_wizard=True)

    with pytest.raises(DuplicateParticipantViolation):
        await PrepareSlotUseCase(qm_uow, user_uow).execute(
            PrepareSlotRequestDTO(
                quick_match_id=creada.quick_match.id,
                requester_id=ana.id.value,
                participant_id=bea.id.value,
            )
        )


def _prepara(qm_uow, user_uow, partida_id, quien, sitio):
    return PrepareSlotUseCase(qm_uow, user_uow).execute(
        PrepareSlotRequestDTO(
            quick_match_id=partida_id, requester_id=quien.id.value, participant_id=sitio
        )
    )


async def test_prepare_slot_in_old_pending_raises(qm_uow, golf_course_uow, user_uow):
    """
    G5. Given una partida sin empezar de antes (no del asistente)
    When: Ana prepara un sitio de WhatsApp en ella
    Then: NotFromWizardError (409), y la partida sigue igual (sin marca ni sitio)
    """
    from src.modules.quick_match.application.exceptions import NotFromWizardError

    ana = await create_user(user_uow, "g5@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    vieja = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo)

    with pytest.raises(NotFromWizardError):
        await _prepara(qm_uow, user_uow, vieja.quick_match.id, ana, uuid4())

    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(QuickMatchId(vieja.quick_match.id))
    assert not guardada.from_wizard
    assert len(guardada.participants) == 1


@pytest.mark.parametrize("como", ["quitado", "ocupado"])
async def test_prepare_slot_late_retry_does_not_revive(qm_uow, golf_course_uow, user_uow, como):
    """
    G6. Given un sitio preparado que ya se quitó (se cerró el formulario) o que ya ocupó Juan
    When: llega tarde un reintento de prepararlo con el mismo id
    Then: devuelve la partida sin tocarla: el sitio no revive
    """
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    ana = await create_user(user_uow, f"g6{como}@test.com")
    juan = await create_user(user_uow, f"g6j{como}@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    creada = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, from_wizard=True)
    sitio = uuid4()
    await _prepara(qm_uow, user_uow, creada.quick_match.id, ana, sitio)
    async with qm_uow:
        partida = await qm_uow.quick_matches.find_by_id(QuickMatchId(creada.quick_match.id))
        if como == "quitado":
            partida.remove_participant(ParticipantId(sitio), by_creator=True)
        else:
            partida.confirm_slot(ParticipantId(sitio), "Juan", None, TeeColor.WHITE, None)
            partida.claim_slot(ParticipantId(sitio), juan.id, uuid4(), ahora_utc_sin_zona())
        await qm_uow.quick_matches.update(partida)
        antes = [p.participant_id for p in partida.participants]

    respuesta = await _prepara(qm_uow, user_uow, creada.quick_match.id, ana, sitio)

    assert respuesta.created is False
    partes = respuesta.quick_match.participants
    assert [p.participant_id for p in partes] == [i.value for i in antes]
    assert all(not p.prepared for p in partes)


async def test_create_same_web_id_at_once_returns_same(qm_uow, golf_course_uow, user_uow):
    """
    G7. Given el id que genera la web
    When: dos peticiones de Ana lo crean a la vez y la otra la guarda antes (guardar choca)
    Then: la segunda devuelve la misma (`created` false), sin error
    """
    ana = await create_user(user_uow, "g7@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    web = uuid4()
    original = qm_uow.quick_matches.add

    async def la_otra_gano(partida):
        # La otra petición la guardó antes: al guardar esta, el id ya está
        await original(partida)
        await original(partida)

    qm_uow.quick_matches.add = la_otra_gano

    resultado = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, quick_match_id=web)

    assert (resultado.created, resultado.quick_match.id) == (False, web)


async def test_create_other_saving_error_propagates(qm_uow, golf_course_uow, user_uow):
    """
    G8. Given el id de la web, y un fallo al guardar que no es el de un id repetido
    When: Ana crea la partida
    Then: el error sigue su camino (no se toma por un reintento)
    """
    ana = await create_user(user_uow, "g8@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)

    original = qm_uow.quick_matches.add

    async def falla(partida):
        # Guardada, pero falla otra cosa: no es un reintento, aunque la partida ya esté
        await original(partida)
        raise RuntimeError("database is gone")

    qm_uow.quick_matches.add = falla

    with pytest.raises(RuntimeError, match="database is gone"):
        await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, quick_match_id=uuid4())


async def test_confirm_slot_in_old_pending_raises(qm_uow, golf_course_uow, user_uow):
    """
    G9. Given una partida sin empezar de antes (no del asistente) con un hueco libre
    When: Ana lo confirma como un sitio de WhatsApp
    Then: NotFromWizardError, como al prepararlo
    """
    from src.modules.quick_match.application.dto.quick_match_dto import ConfirmSlotRequestDTO
    from src.modules.quick_match.application.exceptions import NotFromWizardError
    from src.modules.quick_match.application.use_cases.confirm_slot_use_case import (
        ConfirmSlotUseCase,
    )

    ana = await create_user(user_uow, "g9@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    vieja = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo)
    sitio = ParticipantId(uuid4())
    async with qm_uow:
        partida = await qm_uow.quick_matches.find_by_id(QuickMatchId(vieja.quick_match.id))
        partida.prepare_slot(sitio)
        await qm_uow.quick_matches.update(partida)

    with pytest.raises(NotFromWizardError):
        await ConfirmSlotUseCase(qm_uow, user_uow, golf_course_uow).execute(
            ConfirmSlotRequestDTO(
                quick_match_id=vieja.quick_match.id,
                requester_id=ana.id.value,
                participant_id=sitio.value,
                first_name="Juan",
                tee_color="WHITE",
                tee_gender="MALE",
            )
        )


class _Bloqueos:
    def __init__(self, con: set):
        self._con = con
        self.preguntas: list = []

    async def hay_bloqueo(self, uno, otros):
        self.preguntas.append((uno, set(otros)))
        return uno in self._con


@pytest.mark.parametrize("bloqueado", [True, False])
async def test_add_friend_blocked_with_who_joined_by_link_refused(
    qm_uow, golf_course_uow, social_uow, user_uow, bloqueado
):
    """
    G10. Given la partida de Ana en la que Juan ya entró con su enlace, y Bea, amiga de Ana,
         con (o sin) un bloqueo con Juan
    When: Ana añade a Bea, y lo mismo al iniciar la guardada con Bea
    Then: con bloqueo, PlayersBlockedError sin añadirla; sin él, entra
    """
    from src.modules.quick_match.application.dto.quick_match_dto import AddParticipantRequestDTO
    from src.modules.quick_match.application.exceptions import PlayersBlockedError
    from src.modules.quick_match.application.use_cases.add_friend_to_quick_match_use_case import (
        AddFriendToQuickMatchUseCase,
    )
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
    from tests.unit.modules.quick_match.conftest import create_accepted_friendship

    ana = await create_user(user_uow, f"g10a{bloqueado}@test.com")
    juan = await create_user(user_uow, f"g10j{bloqueado}@test.com")
    bea = await create_user(user_uow, f"g10b{bloqueado}@test.com")
    await create_accepted_friendship(social_uow, ana.id, bea.id)
    campo = await create_golf_course(golf_course_uow, ana.id)
    creada = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, from_wizard=True)
    sitio = ParticipantId(uuid4())
    async with qm_uow:
        partida = await qm_uow.quick_matches.find_by_id(QuickMatchId(creada.quick_match.id))
        partida.prepare_slot(sitio)
        partida.confirm_slot(sitio, "Juan", None, TeeColor.WHITE, None)
        partida.claim_slot(sitio, juan.id, uuid4(), ahora_utc_sin_zona())
        await qm_uow.quick_matches.update(partida)
    bloqueos = _Bloqueos({bea.id} if bloqueado else set())
    caso = AddFriendToQuickMatchUseCase(qm_uow, social_uow, user_uow, golf_course_uow, bloqueos)
    pide = AddParticipantRequestDTO(
        quick_match_id=creada.quick_match.id,
        requester_id=ana.id.value,
        friend_user_id=bea.id.value,
    )

    if bloqueado:
        with pytest.raises(PlayersBlockedError):
            await caso.execute(pide)
    else:
        await caso.execute(pide)

    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(QuickMatchId(creada.quick_match.id))
    assert guardada.is_participant(ParticipantId(bea.id.value)) is not bloqueado
    assert bloqueos.preguntas == [(bea.id, {ana.id, juan.id})]


async def test_start_saved_with_friend_blocked_with_joined_refused(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    G10. Given la partida del asistente en la que Juan ya entró con su enlace, y Bea, amiga de
         Ana, con un bloqueo con Juan
    When: Ana la inicia con Bea como amiga
    Then: PlayersBlockedError (409 PLAYERS_BLOCKED), y sigue sin empezar
    """
    from src.modules.quick_match.application.dto.quick_match_dto import (
        CreateAndStartQuickMatchRequestDTO,
    )
    from src.modules.quick_match.application.exceptions import PlayersBlockedError
    from src.modules.quick_match.application.use_cases.create_and_start_quick_match_use_case import (
        CreateAndStartQuickMatchUseCase,
    )
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
    from tests.unit.modules.quick_match.conftest import create_accepted_friendship

    ana = await create_user(user_uow, "g10s@test.com")
    juan = await create_user(user_uow, "g10sj@test.com")
    bea = await create_user(user_uow, "g10sb@test.com")
    await create_accepted_friendship(social_uow, ana.id, bea.id)
    campo = await create_golf_course(golf_course_uow, ana.id)
    creada = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, from_wizard=True)
    sitio = ParticipantId(uuid4())
    async with qm_uow:
        partida = await qm_uow.quick_matches.find_by_id(QuickMatchId(creada.quick_match.id))
        partida.prepare_slot(sitio)
        partida.confirm_slot(sitio, "Juan", None, TeeColor.WHITE, None)
        partida.claim_slot(sitio, juan.id, uuid4(), ahora_utc_sin_zona())
        await qm_uow.quick_matches.update(partida)

    bloqueos = _Bloqueos({bea.id})

    with pytest.raises(PlayersBlockedError):
        await CreateAndStartQuickMatchUseCase(
            qm_uow, golf_course_uow, social_uow, user_uow, bloqueos=bloqueos
        ).execute(
            CreateAndStartQuickMatchRequestDTO(
                quick_match_id=creada.quick_match.id,
                creator_id=ana.id.value,
                golf_course_id=campo.id.value,
                scoring_format="STABLEFORD",
                participants=[{"kind": "FRIEND", "friend_user_id": bea.id.value}],
                scorer_user_ids=[ana.id.value],
            )
        )

    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(QuickMatchId(creada.quick_match.id))
    assert guardada.status.is_pending()
    assert not guardada.is_participant(ParticipantId(bea.id.value))
    assert bloqueos.preguntas == [(bea.id, {ana.id, juan.id})]


async def test_map_claimed_slot_for_creator_only_shows_slot_id(qm_uow, golf_course_uow, user_uow):
    """
    G11. Given la partida del asistente en la que Juan ocupó el sitio con su enlace
    When: la ven Ana (la creadora) y Juan
    Then: Ana ve en la fila de Juan el id del sitio (`slot_id`), para pedir otro enlace tras
          liberarle; Juan no (null), ni en las demás filas
    """
    from src.modules.quick_match.application.mappers.quick_match_mapper import (
        QuickMatchDTOMapper,
    )
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    ana = await create_user(user_uow, "g11a@test.com")
    juan = await create_user(user_uow, "g11j@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    creada = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, from_wizard=True)
    sitio = ParticipantId(uuid4())
    async with qm_uow:
        partida = await qm_uow.quick_matches.find_by_id(QuickMatchId(creada.quick_match.id))
    partida.prepare_slot(sitio)
    partida.confirm_slot(sitio, "Juan", None, TeeColor.WHITE, None)
    partida.claim_slot(sitio, juan.id, uuid4(), ahora_utc_sin_zona())

    de_ana = await QuickMatchDTOMapper.to_response_dto(partida, user_uow, requester_id=ana.id)
    de_juan = await QuickMatchDTOMapper.to_response_dto(partida, user_uow, requester_id=juan.id)

    assert {p.participant_id: p.slot_id for p in de_ana.participants} == {
        ana.id.value: None,
        juan.id.value: sitio.value,
    }
    assert all(p.slot_id is None for p in de_juan.participants)


async def test_start_saved_with_claimer_makes_him_scorer(
    qm_uow, golf_course_uow, social_uow, user_uow
):
    """
    G12. Given la partida del asistente en la que Juan ya entró con su enlace
    When: Ana la inicia contando solo consigo entre los anotadores
    Then: Juan queda de anotador de sí mismo, como si hubiera entrado en juego
    """
    from src.modules.quick_match.application.dto.quick_match_dto import (
        CreateAndStartQuickMatchRequestDTO,
    )
    from src.modules.quick_match.application.use_cases.create_and_start_quick_match_use_case import (
        CreateAndStartQuickMatchUseCase,
    )
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    ana = await create_user(user_uow, "g12a@test.com")
    juan = await create_user(user_uow, "g12j@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    creada = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, from_wizard=True)
    sitio = ParticipantId(uuid4())
    async with qm_uow:
        partida = await qm_uow.quick_matches.find_by_id(QuickMatchId(creada.quick_match.id))
        partida.prepare_slot(sitio)
        partida.confirm_slot(sitio, "Juan", None, TeeColor.WHITE, None)
        partida.claim_slot(sitio, juan.id, uuid4(), ahora_utc_sin_zona())
        await qm_uow.quick_matches.update(partida)

    iniciada = await CreateAndStartQuickMatchUseCase(
        qm_uow, golf_course_uow, social_uow, user_uow
    ).execute(
        CreateAndStartQuickMatchRequestDTO(
            quick_match_id=creada.quick_match.id,
            creator_id=ana.id.value,
            golf_course_id=campo.id.value,
            scoring_format="STABLEFORD",
            scorer_user_ids=[ana.id.value],
        )
    )

    assert iniciada.quick_match.status == "IN_PROGRESS"
    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(QuickMatchId(creada.quick_match.id))
    assert guardada.is_scorer(ParticipantId(juan.id.value))


async def _con_sitio_ocupado(qm_uow, golf_course_uow, user_uow, correo: str):
    """La partida del asistente con un sitio confirmado que ocupó Juan; Ana, la creadora."""
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    ana = await create_user(user_uow, f"{correo}a@test.com")
    juan = await create_user(user_uow, f"{correo}j@test.com")
    otro = await create_user(user_uow, f"{correo}o@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    creada = await _crea(qm_uow, golf_course_uow, user_uow, ana, campo, from_wizard=True)
    sitio = ParticipantId(uuid4())
    async with qm_uow:
        partida = await qm_uow.quick_matches.find_by_id(QuickMatchId(creada.quick_match.id))
    partida.prepare_slot(sitio)
    partida.confirm_slot(sitio, "Juan", None, TeeColor.WHITE, None)
    partida.claim_slot(sitio, juan.id, uuid4(), ahora_utc_sin_zona())
    return partida, sitio, ana, juan, otro


async def _released(partida, user_uow, quien, now=None) -> dict:
    from src.modules.quick_match.application.mappers.quick_match_mapper import (
        QuickMatchDTOMapper,
    )

    dto = await QuickMatchDTOMapper.to_response_dto(
        partida, user_uow, requester_id=quien.id, now=now
    )
    return {p.participant_id: p.released for p in dto.participants}


async def test_map_released_slot_for_creator_only_shows_released(qm_uow, golf_course_uow, user_uow):
    """
    G13. Given la partida del asistente en juego en la que Juan ocupó el sitio
    When: Ana le libera y la miran Ana, Juan y otro
    Then: Ana ve el sitio (su id de antes) libre con `released` true, para ofrecer «Enviar
          otro enlace» también al volver; Juan y el otro, false en todas las filas
    """
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    partida, sitio, ana, juan, otro = await _con_sitio_ocupado(
        qm_uow, golf_course_uow, user_uow, "g13"
    )
    partida.start([partida.creator_participant_id])
    partida.release_slot(ParticipantId(juan.id.value), ahora_utc_sin_zona())

    assert await _released(partida, user_uow, ana) == {ana.id.value: False, sitio.value: True}
    for quien in (juan, otro):
        assert not any((await _released(partida, user_uow, quien)).values())


async def test_map_reclaimed_slot_after_release_is_not_released(qm_uow, golf_course_uow, user_uow):
    """
    G14. Given el sitio que Ana liberó de Juan
    When: lo ocupa otro (Bea) con el enlace nuevo
    Then: la marca se va: `released` false también para Ana
    """
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    partida, sitio, ana, juan, bea = await _con_sitio_ocupado(
        qm_uow, golf_course_uow, user_uow, "g14"
    )
    partida.start([partida.creator_participant_id])
    partida.release_slot(ParticipantId(juan.id.value), ahora_utc_sin_zona())
    partida.claim_slot(sitio, bea.id, uuid4(), ahora_utc_sin_zona())

    assert await _released(partida, user_uow, ana) == {ana.id.value: False, bea.id.value: False}
    assert partida.find_participant(ParticipantId(bea.id.value)).released_claim is None


async def test_map_slot_freed_before_start_is_released_unless_never_claimed(
    qm_uow, golf_course_uow, user_uow
):
    """
    G15. Given antes de empezar: un sitio que nadie ocupó, el de Juan (Ana le quita) y el de
    Luis (se va él)
    When: Ana mira la partida
    Then: el que nadie ocupó, false; los otros dos, true: volvieron a quedar libres tras
          ocuparlos, y Ana puede mandarles otro enlace (Agustín, 16 dic 2026)
    """
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    partida, sitio, ana, juan, luis = await _con_sitio_ocupado(
        qm_uow, golf_course_uow, user_uow, "g15"
    )
    el_de_luis = ParticipantId(uuid4())
    libre = ParticipantId(uuid4())
    for hueco, nombre in ((el_de_luis, "Luis"), (libre, "Rafa")):
        partida.prepare_slot(hueco)
        partida.confirm_slot(hueco, nombre, None, TeeColor.WHITE, None)
    partida.claim_slot(el_de_luis, luis.id, uuid4(), ahora_utc_sin_zona())
    partida.remove_participant(ParticipantId(juan.id.value), by_creator=True)
    partida.remove_participant(ParticipantId(luis.id.value))

    assert await _released(partida, user_uow, ana) == {
        ana.id.value: False,
        sitio.value: True,
        el_de_luis.value: True,
        libre.value: False,
    }


async def test_map_released_slot_with_closed_window_is_not_released(
    qm_uow, golf_course_uow, user_uow
):
    """
    G16. Given el sitio que Ana liberó de Juan en juego
    When: Ana mira la partida cancelada, y otra terminada dentro y fuera de las 48 h
    Then: `released` false cancelada y fuera de plazo: ya no se puede ocupar; dentro, true
    """
    from datetime import timedelta

    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    vistas = []
    for correo in ("g16c", "g16t"):
        partida, sitio, ana, juan, _ = await _con_sitio_ocupado(
            qm_uow, golf_course_uow, user_uow, correo
        )
        partida.start([partida.creator_participant_id])
        partida.release_slot(ParticipantId(juan.id.value), ahora_utc_sin_zona())
        vistas.append((partida, sitio, ana))
    (cancelada, _, ana_c), (terminada, sitio_t, ana_t) = vistas
    cancelada.cancel()
    fin = ahora_utc_sin_zona()
    terminada.complete(fin)

    assert not any((await _released(cancelada, user_uow, ana_c)).values())
    dentro = await _released(terminada, user_uow, ana_t, now=fin + timedelta(hours=48))
    fuera = await _released(terminada, user_uow, ana_t, now=fin + timedelta(hours=49))
    assert dentro[sitio_t.value] is True
    assert not any(fuera.values())
