"""
El número del icono de la app (ADR-063, casos 10, 13, 15 y 16 de la tabla).

    #    situación                                                    | número
    -----|-----------------------------------------------------------|--------
    B1   nada nuevo ni pendiente, con hándicap                       | 0
    B2   dos tarjetas nuevas en Actividad                             | 2
    B3   lo de las competiciones y las partidas rápidas               | se suma
    B4   sin hándicap                                                 | +1
    B5   tres solicitudes de amistad sin responder                    | +1 (como la
                                                                        tarjeta), y sus
                                                                        avisos no suman
    B6   el aviso de una invitación por contestar                     | no suma: ya
                                                                        cuenta como
                                                                        invitación
    B7   más de 99                                                    | 99
    B8   el correo, a las competiciones con su verificación           | tal cual
    B9   el aviso de una plaza de la lista de espera aún sin ver,     | no suma: ya
         de hándicaps sin actualizar o de RFEG sin encontrar,         | cuenta como
         con su pendiente contado                                     | pendiente
    B10  el aviso de una plaza ya vista (sin pendiente contado), o    | suma, como
         de otra franja o competición que la contada                  | cualquier aviso
    N1   el aviso «reabierta» sin ver de una partida que sigue en     | no suma: ya
         juego (API #146, decisión 6)                                 | cuenta la partida
    N1   el de una que ya se terminó otra vez                         | suma
"""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from src.modules.social.application.dto.badge_dto import GetMyBadgeRequestDTO
from src.modules.social.application.ports.pending_actions_interface import (
    CompetitionPendingActions,
    CompetitionPendingActionsInterface,
    QuickMatchesInPlay,
    QuickMatchesInPlayInterface,
)
from src.modules.social.application.use_cases.get_my_badge_use_case import GetMyBadgeUseCase
from src.modules.social.domain.entities.activity_event import ActivityEvent
from src.modules.social.domain.entities.friendship import Friendship
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.social.domain.value_objects.friendship_id import FriendshipId
from src.modules.social.domain.value_objects.friendship_status import FriendshipStatus
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as InMemoryUserUnitOfWork,
)

pytestmark = pytest.mark.asyncio

VISITA = datetime(2026, 12, 1, 12, 0)
DESPUES = VISITA + timedelta(hours=1)
AHORA = datetime(2026, 12, 3, 12, 0)


class _Competiciones(CompetitionPendingActionsInterface):
    def __init__(self, cuantas: int = 0):
        self.cuantas = cuantas
        self.avisos: frozenset[tuple[ActivityEventType, str]] = frozenset()
        self.con: tuple | None = None

    async def count(self, user_id, email, email_verified):
        self.con = (user_id, email, email_verified)
        return CompetitionPendingActions(total=self.cuantas, notices=self.avisos)


class _Rapidas(QuickMatchesInPlayInterface):
    def __init__(self, cuantas: int = 0):
        self.cuantas = cuantas
        self.ids: tuple[str, ...] = ()

    async def in_play(self, user_id):
        return QuickMatchesInPlay(total=self.cuantas or len(self.ids), ids=frozenset(self.ids))


class _Escena:
    def __init__(self):
        self.social = InMemorySocialUnitOfWork()
        self.users = InMemoryUserUnitOfWork()
        self.competiciones = _Competiciones()
        self.rapidas = _Rapidas()

    async def persona(self, nombre: str = "Ana", handicap: float | None = 12.4) -> User:
        user = User.create(
            first_name=nombre,
            last_name="Garcia",
            email_str=f"badge_{uuid4().hex[:8]}@test.com",
            plain_password="SecureP@ssw0rd123",
        )
        user.mark_feed_as_seen(VISITA)
        if handicap is not None:
            user.update_handicap(handicap)
        async with self.users:
            await self.users.users.save(user)
        return user

    async def eventos(self, user: User, *tipos: ActivityEventType) -> None:
        await self.avisos(user, *((tipo, f"origen-{i}") for i, tipo in enumerate(tipos)))

    async def avisos(self, user: User, *avisos: tuple[ActivityEventType, str]) -> None:
        async with self.social:
            await self.social.activity_events.add_many(
                [
                    ActivityEvent.create(
                        user_id=user.id,
                        type=tipo,
                        occurred_at=DESPUES,
                        source_match_id=origen,
                        published_at=DESPUES + timedelta(seconds=i),
                    )
                    for i, (tipo, origen) in enumerate(avisos)
                ]
            )

    async def solicitud(self, de: User, a: User) -> None:
        async with self.social:
            await self.social.friendships.add(
                Friendship.reconstruct(
                    id=FriendshipId(uuid4()),
                    requester_id=de.id,
                    addressee_id=a.id,
                    status=FriendshipStatus.PENDING,
                    blocked_by=None,
                    created_at=DESPUES,
                    updated_at=DESPUES,
                )
            )

    async def numero(self, user: User) -> int:
        caso = GetMyBadgeUseCase(
            self.social, self.users, self.competiciones, self.rapidas, reloj=lambda: AHORA
        )
        return (await caso.execute(GetMyBadgeRequestDTO(user_id=str(user.id.value)))).count


@pytest.fixture
def e() -> _Escena:
    return _Escena()


async def test_badge_with_nothing_new_nor_pending_is_zero(e):
    """B1. Given nada nuevo ni pendiente, con hándicap / When se pide / Then 0."""
    assert await e.numero(await e.persona()) == 0


async def test_badge_counts_new_activity_cards(e):
    """B2. Given dos tarjetas nuevas en Actividad / When se pide / Then 2."""
    yo = await e.persona()
    await e.eventos(yo, ActivityEventType.ENROLLMENT_APPROVED, ActivityEventType.TEE_TIME_ASSIGNED)

    assert await e.numero(yo) == 2


async def test_badge_adds_competitions_and_quick_matches(e):
    """B3. Given 3 cosas en competiciones y 2 partidas rápidas en juego / Then 5."""
    yo = await e.persona()
    e.competiciones.cuantas, e.rapidas.cuantas = 3, 2

    assert await e.numero(yo) == 5


async def test_badge_adds_one_without_handicap(e):
    """B4. Given sin hándicap / When se pide / Then 1."""
    assert await e.numero(await e.persona(handicap=None)) == 1


async def _con_el_aviso_de_la_ficha(e, user: User) -> User:
    """La RFEG no le encontró: se le enciende el aviso fijo (ADR-070)."""
    user.update_profile(country_code_str="ES")
    user.federacion_no_lo_encontro(a_peticion_suya=False)
    assert user.rfeg_record_pending
    async with e.users:
        await e.users.users.save(user)
    return user


async def test_badge_adds_one_with_the_federation_record_notice(e):
    """B4b. Given con hándicap y el aviso de la ficha encendido / When se pide / Then 1."""
    yo = await _con_el_aviso_de_la_ficha(e, await e.persona())

    assert await e.numero(yo) == 1


async def test_badge_no_handicap_and_the_record_notice_count_once(e):
    """B4c. Given sin hándicap Y con el aviso de la ficha / When se pide / Then 1, no 2."""
    yo = await _con_el_aviso_de_la_ficha(e, await e.persona(handicap=None))

    assert await e.numero(yo) == 1


async def test_badge_not_federated_turns_the_record_notice_off(e):
    """B4d. Given el aviso encendido / When dice «No estoy federado» / Then 0."""
    yo = await _con_el_aviso_de_la_ficha(e, await e.persona())
    yo.declara_no_federado()
    async with e.users:
        await e.users.users.save(yo)

    assert await e.numero(yo) == 0


async def test_badge_friend_requests_count_once_and_their_entries_do_not_add(e):
    """
    B5. Given tres solicitudes de amistad recibidas y nuevas (que Actividad cuenta)
    When: Se pide el número
    Then: 1, como la fila de la tarjeta de la web
    """
    yo = await e.persona()
    for nombre in ("Luis", "Eva", "Pep"):
        await e.solicitud(await e.persona(nombre), yo)

    assert await e.numero(yo) == 1


async def test_badge_pending_invitation_entry_does_not_add(e):
    """
    B6. Given el aviso nuevo de una invitación aún por contestar (y una tarjeta más),
        con la invitación contada en las competiciones
    When: Se pide el número
    Then: 2 (la invitación una vez y la tarjeta), no 3
    """
    yo = await e.persona()
    await e.avisos(
        yo,
        (ActivityEventType.INVITED_TO_TOURNAMENT, "inv-1"),
        (ActivityEventType.ENROLLMENT_APPROVED, "comp-1"),
    )
    e.competiciones.cuantas = 1
    e.competiciones.avisos = frozenset({(ActivityEventType.INVITED_TO_TOURNAMENT, "inv-1")})

    assert await e.numero(yo) == 2


async def test_badge_is_capped_at_99(e):
    """B7. Given 80 en competiciones, 30 partidas rápidas y sin hándicap / Then 99."""
    yo = await e.persona(handicap=None)
    e.competiciones.cuantas, e.rapidas.cuantas = 80, 30

    assert await e.numero(yo) == 99


async def test_badge_passes_email_and_its_verification_to_competitions(e):
    """B8. Given una cuenta sin verificar / When se pide / Then el puerto recibe el correo y
    que no está verificado (casa invitaciones solo verificado, F-07)."""
    yo = await e.persona()

    await e.numero(yo)

    assert e.competiciones.con == (yo.id, str(yo.email.value), False)


PLAZA = ActivityEventType.PLACE_FROM_WAITING_LIST
SIN_ACTUALIZAR = ActivityEventType.HANDICAPS_NOT_UPDATED
NO_ENCONTRADO = ActivityEventType.RFEG_HANDICAP_NOT_FOUND


@pytest.mark.parametrize("tipo", [PLAZA, SIN_ACTUALIZAR, NO_ENCONTRADO])
async def test_badge_notice_of_a_counted_pending_item_does_not_add(e, tipo):
    """
    B9. Given el aviso nuevo de una plaza (o de hándicaps sin actualizar, o de RFEG sin
        encontrar) y ese mismo pendiente contado por las competiciones
    When: Se pide el número
    Then: 1: el pendiente, no también su aviso
    """
    yo = await e.persona()
    await e.avisos(yo, (tipo, "origen-1"))
    e.competiciones.cuantas = 1
    e.competiciones.avisos = frozenset({(tipo, "origen-1")})

    assert await e.numero(yo) == 1


async def test_badge_notice_without_its_pending_item_counts():
    """
    B10. Given el aviso nuevo de una plaza ya vista (las competiciones no la cuentan)
    When: Se pide el número
    Then: 1: el aviso cuenta como cualquier otro
    """
    e = _Escena()
    yo = await e.persona()
    await e.avisos(yo, (PLAZA, "franja-vista"))

    assert await e.numero(yo) == 1


async def test_badge_only_the_matching_notice_is_skipped(e):
    """
    B10. Given avisos de dos plazas y de dos competiciones sin actualizar, y contadas solo
         una plaza y una competición (y un aviso de otro tipo con el mismo origen)
    When: Se pide el número
    Then: 2 pendientes + los 3 avisos que no son de lo contado = 5
    """
    yo = await e.persona()
    await e.avisos(
        yo,
        (PLAZA, "franja-1"),
        (PLAZA, "franja-2"),
        (SIN_ACTUALIZAR, "comp-1"),
        (SIN_ACTUALIZAR, "comp-2"),
        (NO_ENCONTRADO, "franja-1"),
    )
    e.competiciones.cuantas = 2
    e.competiciones.avisos = frozenset({(PLAZA, "franja-1"), (SIN_ACTUALIZAR, "comp-1")})

    assert await e.numero(yo) == 5


async def test_badge_invitation_notice_not_counted_as_pending_counts(e):
    """
    B10. Given el aviso nuevo de una invitación que las competiciones no cuentan (no casa
         con su cuenta ni con su correo verificado)
    When: Se pide el número
    Then: 1: el aviso cuenta como cualquier otro
    """
    yo = await e.persona()
    await e.avisos(yo, (ActivityEventType.INVITED_TO_TOURNAMENT, "inv-ajena"))

    assert await e.numero(yo) == 1


class TestPartidaReabierta:
    async def test_n1_the_reopened_notice_of_a_match_in_play_counts_once(self, e):
        ana = await e.persona()
        e.rapidas.ids = ("m1",)
        await e.avisos(ana, (ActivityEventType.QUICK_MATCH_REOPENED, "m1"))

        assert await e.numero(ana) == 1

    async def test_n1_once_finished_again_its_notice_counts(self, e):
        ana = await e.persona()
        await e.avisos(ana, (ActivityEventType.QUICK_MATCH_REOPENED, "m1"))

        assert await e.numero(ana) == 1

    async def test_n1_only_the_notice_of_that_match(self, e):
        ana = await e.persona()
        e.rapidas.ids = ("m1",)
        await e.avisos(ana, (ActivityEventType.QUICK_MATCH_REOPENED, "m2"))

        assert await e.numero(ana) == 2


async def test_badge_entry_request_notice_never_counts_on_its_own(e):
    """
    B14. Given los avisos nuevos de dos que piden entrar por el enlace (ADR-066): uno con
         su solicitud por aprobar (cuenta como pendiente), otro ya aprobado o rechazado
    When: Se pide el número
    Then: solo lo pendiente: el aviso no cuenta por su cuenta (se da por visto al
          aprobar o rechazar; mientras tanto cuenta la solicitud)
    """
    yo = await e.persona()
    e.competiciones.cuantas = 1
    await e.eventos(
        yo,
        ActivityEventType.INVITE_LINK_ENTRY_REQUESTED,
        ActivityEventType.INVITE_LINK_ENTRY_REQUESTED,
    )

    assert await e.numero(yo) == 1


async def test_badge_silent_notice_never_counts(e):
    """
    B15. Given un aviso nuevo «se ha unido» publicado en silencio (entró al apagar la
         aprobación: se resolvió, cuenta como visto) y otro normal
    When: Se pide el número
    Then: 1: el silencioso no cuenta (decisión del dueño, 11 dic 2026)
    """
    yo = await e.persona()
    async with e.social:
        await e.social.activity_events.add_many(
            [
                ActivityEvent.create(
                    user_id=yo.id,
                    type=ActivityEventType.INVITE_LINK_JOINED,
                    occurred_at=DESPUES,
                    source_match_id=f"origen-{i}",
                    payload={"silent": True} if i == 0 else {},
                    published_at=DESPUES + timedelta(seconds=i),
                )
                for i in range(2)
            ]
        )

    assert await e.numero(yo) == 1
