"""
Tests de la partida rapida de un amigo vista en solo lectura (bloque K, 22 oct 2026).

La tabla aprobada por Agustin:

- K1: se ve la partida TERMINADA si quien mira es amigo de al menos uno de sus
  jugadores con cuenta, ese amigo publica su actividad, no hay bloqueo entre los
  dos y el amigo no la tiene en la papelera.
- K2: en curso no se ve.
- K3: se ve todo (tarjeta y clasificacion), sin poder tocar nada.
- K4: los nombres, como en Actividad: con quien haya un bloqueo o tenga la
  cuenta desactivada, «un jugador» (nombre nulo); los invitados, «un
  invitado» (nombre nulo).
- K5: sin acceso, 403.
- K6: los participantes, igual que siempre.
- G5 (BE #717): el nombre y los apellidos del invitado, por separado, siguen la
  misma regla que su nombre: quien no jugo no los ve; quien jugo, si.
"""

from uuid import uuid4

import pytest

from src.modules.quick_match.application.dto.quick_match_dto import (
    QuickMatchDetailResponseDTO,
    SharedQuickMatchDetailResponseDTO,
)
from src.modules.quick_match.application.exceptions import (
    NotQuickMatchParticipantError,
    QuickMatchNotFoundError,
    QuickMatchNotSharedError,
)
from src.modules.quick_match.application.use_cases.get_quick_match_use_case import (
    GetQuickMatchUseCase,
)
from src.modules.quick_match.application.use_cases.get_shared_quick_match_use_case import (
    GetSharedQuickMatchUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.entities.quick_match_hole_score import QuickMatchHoleScore
from src.modules.quick_match.domain.services.scoring_coverage_service import (
    ScoringCoverageService,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_hole_score_id import (
    QuickMatchHoleScoreId,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.social.domain.entities.friendship import Friendship
from src.modules.social.domain.value_objects.friendship_id import FriendshipId
from src.shared.domain.services.match_play_scoring import MatchPlayScoring
from src.shared.domain.value_objects.scoring_format import ScoringFormat
from tests.unit.modules.quick_match.conftest import (
    create_accepted_friendship,
    create_golf_course,
    create_user,
    unique_email,
)

pytestmark = pytest.mark.asyncio


# ==================== Montaje ====================


async def _block(social_uow, blocker_id, blocked_id) -> None:
    async with social_uow:
        await social_uow.friendships.add(
            Friendship.create_blocked(
                id=FriendshipId.generate(), blocker_id=blocker_id, blocked_id=blocked_id
            )
        )


async def _save_user(user_uow, user) -> None:
    async with user_uow:
        await user_uow.users.save(user)


class _Escena:
    """Una partida stableford de Ana (creadora), Bea, Carlos y un invitado."""

    def __init__(self, qm_uow, user_uow, social_uow, golf_course_uow):
        self.qm_uow = qm_uow
        self.user_uow = user_uow
        self.social_uow = social_uow
        self.golf_course_uow = golf_course_uow

    async def montar(self, *, completar: bool = True, iniciar: bool = True) -> "_Escena":
        self.ana = await create_user(self.user_uow, unique_email("ana"))
        self.bea = await create_user(self.user_uow, unique_email("bea"))
        self.carlos = await create_user(self.user_uow, unique_email("carlos"))
        self.viewer = await create_user(self.user_uow, unique_email("viewer"))
        course = await create_golf_course(self.golf_course_uow, self.ana.id)

        qm = QuickMatch.create(
            id=QuickMatchId.generate(),
            creator_id=self.ana.id,
            golf_course_id=course.id,
            scoring_format=ScoringFormat.STABLEFORD,
        )
        qm.add_participant(QuickMatchParticipant.for_user(self.bea.id))
        qm.add_participant(QuickMatchParticipant.for_user(self.carlos.id))
        self.guest = QuickMatchParticipant.for_guest("Gonzalo", "Invitado", handicap=12.0)
        qm.add_participant(self.guest)
        if iniciar:
            qm.start([qm.creator_participant_id, ParticipantId(self.bea.id.value)])
        if iniciar and completar:
            qm.complete()
        async with self.qm_uow:
            await self.qm_uow.quick_matches.add(qm)
            await self.qm_uow.quick_match_hole_scores.add(
                QuickMatchHoleScore.create(
                    id=QuickMatchHoleScoreId.generate(),
                    quick_match_id=qm.id,
                    hole_number=1,
                    participant_id=qm.creator_participant_id,
                    score=4,
                    recorded_by_participant_id=qm.creator_participant_id,
                )
            )
        self.qm = qm
        return self

    async def ocultar_para(self, user) -> None:
        self.qm.hide_for(ParticipantId(user.id.value))
        async with self.qm_uow:
            await self.qm_uow.quick_matches.update(self.qm)

    def caso_de_uso(self) -> GetSharedQuickMatchUseCase:
        return GetSharedQuickMatchUseCase(
            self.qm_uow,
            self.user_uow,
            self.social_uow,
            MatchPlayScoring(),
            ScoringCoverageService(),
            self.golf_course_uow,
        )

    async def ver(self, quien=None) -> SharedQuickMatchDetailResponseDTO:
        quien = quien or self.viewer
        return await self.caso_de_uso().execute(str(self.qm.id.value), str(quien.id.value))

    def nombre_de(self, detalle, participant_id) -> str | None:
        return next(p.name for p in detalle.participants if p.participant_id == participant_id)


@pytest.fixture
async def escena(qm_uow, user_uow, social_uow, golf_course_uow):
    return await _Escena(qm_uow, user_uow, social_uow, golf_course_uow).montar()


# ==================== K1 y K3: el amigo la ve entera ====================


class TestFriendCanViewFinishedMatch:
    async def test_friend_of_one_player_sees_the_whole_card(self, escena):
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)

        detalle = await escena.ver()

        assert detalle.id == escena.qm.id.value
        assert detalle.status == "COMPLETED"
        assert detalle.read_only is True
        assert detalle.viewer_is_participant is False
        assert len(detalle.participants) == 4
        assert [(h.hole_number, h.score) for h in detalle.hole_scores] == [(1, 4)]
        assert len(detalle.participant_strokes) == 4
        assert detalle.scoring_assignments

    async def test_the_shared_view_carries_every_field_of_the_detail(self):
        """Tiene que servir para pintar la pantalla actual: ningun campo menos."""
        assert set(QuickMatchDetailResponseDTO.model_fields) <= set(
            SharedQuickMatchDetailResponseDTO.model_fields
        )

    async def test_h5_the_shared_view_says_when_it_was_played_with_its_zone(self, escena):
        """H5 (25 oct 2026): el instante de juego llega a la vista compartida, con la Z."""
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)

        detalle = await escena.ver()

        assert detalle.played_at is not None
        assert detalle.played_at.tzinfo is not None
        # El contrato con el navegador: sin la zona, new Date() la toma como hora local
        assert f'"played_at":"{detalle.played_at:%Y-%m-%dT%H:%M:%S}' in detalle.model_dump_json()
        assert detalle.model_dump_json().split('"played_at":"')[1].split('"')[0].endswith("Z")

    async def test_friend_sees_the_names_of_players_without_a_block(self, escena):
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)

        detalle = await escena.ver()

        assert escena.nombre_de(detalle, escena.ana.id.value) == escena.ana.display_name
        assert escena.nombre_de(detalle, escena.bea.id.value) == escena.bea.display_name
        assert escena.nombre_de(detalle, escena.carlos.id.value) == escena.carlos.display_name

    async def test_one_friend_with_sharing_off_and_another_on_is_enough(self, escena):
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.carlos.id)
        escena.bea.set_activity_sharing(False)
        await _save_user(escena.user_uow, escena.bea)

        detalle = await escena.ver()

        assert detalle.id == escena.qm.id.value
        assert detalle.status == "COMPLETED"
        assert detalle.read_only is True
        assert detalle.viewer_is_participant is False
        assert [(h.hole_number, h.score) for h in detalle.hole_scores] == [(1, 4)]
        assert escena.nombre_de(detalle, escena.bea.id.value) == escena.bea.display_name
        assert escena.nombre_de(detalle, escena.carlos.id.value) == escena.carlos.display_name

    async def test_the_order_of_the_players_does_not_matter(self, escena):
        """Al reves que el anterior: el que no publica va despues, y con Bea basta."""
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.carlos.id)
        escena.carlos.set_activity_sharing(False)
        await _save_user(escena.user_uow, escena.carlos)

        detalle = await escena.ver()

        assert detalle.id == escena.qm.id.value

    async def test_hidden_by_another_player_does_not_matter(self, escena):
        """La papelera es de cada uno: la de Ana no le quita nada a Bea."""
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
        await escena.ocultar_para(escena.ana)

        detalle = await escena.ver()

        assert detalle.id == escena.qm.id.value


# ==================== K4: los nombres, como en Actividad ====================


class TestNamesFollowTheActivityRule:
    async def test_guest_comes_without_a_name(self, escena):
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)

        detalle = await escena.ver()

        invitado = next(p for p in detalle.participants if p.is_guest)
        assert invitado.name is None

    async def test_hidden_participants_carry_no_personal_field_in_the_shared_view(self, escena):
        """
        Given: quien mira es amigo de Bea, tiene un bloqueo con Carlos y hay un invitado
        When: ve la partida compartida
        Then: el invitado y Carlos (ocultos) no llevan ningun campo personal; solo
            los de la lista blanca. Un campo personal nuevo que `_hide_names` no
            tape hace fallar esto, en vez de escaparse (G5, BE #717; revisores)
        """
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
        await _block(escena.social_uow, escena.carlos.id, escena.viewer.id)
        no_personales = {
            "participant_id",
            "user_id",
            "handicap",
            "team",
            "is_guest",
            "tee_color",
            "tee_gender",
            # Si entró con el enlace (ADR-066): un sí o un no, solo true para el creador
            "joined_via_link",
            # Sin equipo todavía en una por parejas (ADR-066): un sí o un no
            "team_pending",
            # Hueco reservado para el enlace, libre u ocupado (ADR-066): un sí o un no
            "reserved_for_link",
            "claimed",
            # Un sitio de WhatsApp sin confirmar (ADR-067): un sí o un no
            "prepared",
            # Un hueco que liberó el creador (ADR-067): un sí o un no, solo para él
            "released",
        }

        detalle = await escena.ver()

        ocultos = [
            p
            for p in detalle.participants
            if p.is_guest or p.participant_id == escena.carlos.id.value
        ]
        assert len(ocultos) == 2
        for oculto in ocultos:
            personales = {k: v for k, v in oculto.model_dump().items() if k not in no_personales}
            assert personales and all(v is None for v in personales.values()), personales

    async def test_friend_of_one_but_blocked_with_another_hides_that_one(self, escena):
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
        await _block(escena.social_uow, escena.carlos.id, escena.viewer.id)

        detalle = await escena.ver()

        assert escena.nombre_de(detalle, escena.carlos.id.value) is None
        assert escena.nombre_de(detalle, escena.bea.id.value) == escena.bea.display_name

    async def test_a_block_put_by_the_viewer_also_hides_the_name(self, escena):
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
        await _block(escena.social_uow, escena.viewer.id, escena.ana.id)

        detalle = await escena.ver()

        assert escena.nombre_de(detalle, escena.ana.id.value) is None

    async def test_a_blocked_scorer_has_no_name_in_the_assignments(self, escena):
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
        await _block(escena.social_uow, escena.viewer.id, escena.ana.id)

        detalle = await escena.ver()

        nombres = {a.scorer_participant_id: a.scorer_name for a in detalle.scoring_assignments}
        assert nombres[escena.ana.id.value] is None
        assert nombres[escena.bea.id.value] == escena.bea.display_name

    async def test_a_deactivated_player_has_no_name(self, escena):
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
        escena.carlos.deactivate()
        await _save_user(escena.user_uow, escena.carlos)

        detalle = await escena.ver()

        assert escena.nombre_de(detalle, escena.carlos.id.value) is None


# ==================== K2 y K5: quien no la ve ====================


class TestWhoCannotViewIt:
    async def test_a_stranger_gets_forbidden(self, escena):
        with pytest.raises(QuickMatchNotSharedError):
            await escena.ver()

    async def test_friend_with_sharing_off_gets_forbidden(self, escena):
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
        escena.bea.set_activity_sharing(False)
        await _save_user(escena.user_uow, escena.bea)

        with pytest.raises(QuickMatchNotSharedError):
            await escena.ver()

    async def test_match_in_the_friends_trash_gets_forbidden(self, escena):
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
        await escena.ocultar_para(escena.bea)

        with pytest.raises(QuickMatchNotSharedError):
            await escena.ver()

    async def test_deactivated_friend_gives_no_access(self, escena):
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
        escena.bea.deactivate()
        await _save_user(escena.user_uow, escena.bea)

        with pytest.raises(QuickMatchNotSharedError):
            await escena.ver()

    async def test_a_pending_request_is_not_a_friendship(self, escena):
        async with escena.social_uow:
            await escena.social_uow.friendships.add(
                Friendship.create(
                    id=FriendshipId.generate(),
                    requester_id=escena.viewer.id,
                    addressee_id=escena.bea.id,
                )
            )

        with pytest.raises(QuickMatchNotSharedError):
            await escena.ver()

    async def test_match_in_progress_gets_forbidden(
        self, qm_uow, user_uow, social_uow, golf_course_uow
    ):
        escena = await _Escena(qm_uow, user_uow, social_uow, golf_course_uow).montar(
            completar=False
        )
        await create_accepted_friendship(social_uow, escena.viewer.id, escena.bea.id)

        with pytest.raises(QuickMatchNotSharedError):
            await escena.ver()

    async def test_cancelled_match_gets_forbidden(
        self, qm_uow, user_uow, social_uow, golf_course_uow
    ):
        escena = await _Escena(qm_uow, user_uow, social_uow, golf_course_uow).montar(
            completar=False
        )
        await create_accepted_friendship(social_uow, escena.viewer.id, escena.bea.id)
        escena.qm.cancel()
        async with escena.qm_uow:
            await escena.qm_uow.quick_matches.update(escena.qm)

        with pytest.raises(QuickMatchNotSharedError):
            await escena.ver()

    async def test_the_message_does_not_tell_the_state_of_the_match(
        self, qm_uow, user_uow, social_uow, golf_course_uow
    ):
        """
        A quien no participa, el 403 le dice lo mismo este o no terminada la
        partida: si no, deduciria su estado (22 oct 2026).
        """
        terminada = await _Escena(qm_uow, user_uow, social_uow, golf_course_uow).montar()
        with pytest.raises(QuickMatchNotSharedError) as de_la_terminada:
            await terminada.ver()
        en_juego = await _Escena(qm_uow, user_uow, social_uow, golf_course_uow).montar(
            completar=False
        )
        with pytest.raises(QuickMatchNotSharedError) as de_la_que_sigue:
            await en_juego.ver()

        assert str(de_la_terminada.value) == str(de_la_que_sigue.value)

    async def test_unknown_match_is_not_found(self, escena):
        with pytest.raises(QuickMatchNotFoundError):
            await escena.caso_de_uso().execute(str(uuid4()), str(escena.viewer.id.value))


# ==================== K6: los participantes, igual ====================


class TestParticipantsKeepTheirView:
    async def test_participant_sees_it_with_every_name(self, escena):
        await _block(escena.social_uow, escena.bea.id, escena.carlos.id)

        detalle = await escena.ver(escena.bea)

        assert detalle.viewer_is_participant is True
        assert escena.nombre_de(detalle, escena.carlos.id.value) == escena.carlos.display_name
        invitado = next(p for p in detalle.participants if p.is_guest)
        assert invitado.name == "Gonzalo Invitado"
        assert (invitado.first_name, invitado.last_name) == ("Gonzalo", "Invitado")

    async def test_a_participant_who_trashed_it_no_longer_finds_it(self, escena):
        """A quien la tiro le dice que no existe; a otro jugador, que no, se la sigue enseñando."""
        await escena.ocultar_para(escena.bea)

        with pytest.raises(QuickMatchNotFoundError):
            await escena.ver(escena.bea)

        assert (await escena.ver(escena.carlos)).viewer_is_participant is True

    async def test_the_participant_view_matches_the_regular_detail(self, escena):
        regular = await GetQuickMatchUseCase(
            escena.qm_uow,
            escena.user_uow,
            MatchPlayScoring(),
            ScoringCoverageService(),
            escena.golf_course_uow,
        ).execute(str(escena.qm.id.value), str(escena.bea.id.value))

        compartida = await escena.ver(escena.bea)

        assert compartida.model_dump(exclude={"read_only", "viewer_is_participant"}) == (
            regular.model_dump()
        )

    async def test_the_regular_detail_stays_participant_only(self, escena):
        """Ser amigo no abre `GET /quick-matches/{id}`: esa sigue siendo la de anotar."""
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)

        with pytest.raises(NotQuickMatchParticipantError):
            await GetQuickMatchUseCase(
                escena.qm_uow,
                escena.user_uow,
                MatchPlayScoring(),
                ScoringCoverageService(),
                escena.golf_course_uow,
            ).execute(str(escena.qm.id.value), str(escena.viewer.id.value))


class TestParticipantSeesItInAnyState:
    """
    Arreglo del 22 oct (prueba de punta a punta): a un PARTICIPANTE se le responde
    200 con `viewer_is_participant: true` sea cual sea el estado, para que el
    cliente lo lleve a su anotacion. A los demas, igual que antes.
    """

    async def test_participant_of_a_match_in_progress_gets_it(
        self, qm_uow, user_uow, social_uow, golf_course_uow
    ):
        escena = await _Escena(qm_uow, user_uow, social_uow, golf_course_uow).montar(
            completar=False
        )

        detalle = await escena.ver(escena.bea)

        assert detalle.viewer_is_participant is True
        assert detalle.status == "IN_PROGRESS"

    async def test_participant_of_a_pending_match_gets_it(
        self, qm_uow, user_uow, social_uow, golf_course_uow
    ):
        escena = await _Escena(qm_uow, user_uow, social_uow, golf_course_uow).montar(iniciar=False)

        detalle = await escena.ver(escena.carlos)

        assert detalle.viewer_is_participant is True
        assert detalle.status == "PENDING"

    async def test_the_creator_of_a_cancelled_match_gets_it(
        self, qm_uow, user_uow, social_uow, golf_course_uow
    ):
        escena = await _Escena(qm_uow, user_uow, social_uow, golf_course_uow).montar(
            completar=False
        )
        escena.qm.cancel()
        async with escena.qm_uow:
            await escena.qm_uow.quick_matches.update(escena.qm)

        detalle = await escena.ver(escena.ana)

        assert detalle.viewer_is_participant is True
        assert detalle.status == "CANCELLED"

    async def test_a_friend_of_a_pending_match_still_gets_forbidden(
        self, qm_uow, user_uow, social_uow, golf_course_uow
    ):
        escena = await _Escena(qm_uow, user_uow, social_uow, golf_course_uow).montar(iniciar=False)
        await create_accepted_friendship(social_uow, escena.viewer.id, escena.bea.id)

        with pytest.raises(QuickMatchNotSharedError):
            await escena.ver()

    async def test_a_stranger_of_a_match_in_progress_still_gets_forbidden(
        self, qm_uow, user_uow, social_uow, golf_course_uow
    ):
        escena = await _Escena(qm_uow, user_uow, social_uow, golf_course_uow).montar(
            completar=False
        )

        with pytest.raises(QuickMatchNotSharedError):
            await escena.ver()


# ==================== Sin N+1 ====================


class TestReadsInBulk:
    async def test_users_are_read_in_one_go(self, escena, monkeypatch):
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
        uno_a_uno = []
        original = escena.user_uow.users.find_by_id

        async def _espia(user_id):
            uno_a_uno.append(user_id)
            return await original(user_id)

        monkeypatch.setattr(escena.user_uow.users, "find_by_id", _espia)

        await escena.ver()

        assert uno_a_uno == []


# ==================== G1 (F-09): el bloqueado, sin user_id ni hándicap ====================


class TestBlockedPlayerHasNoUserIdNorHandicap:
    """
    En la vista anónima, el jugador con el que hay un bloqueo va sin `user_id` ni
    `handicap` (null), en cualquier sentido del bloqueo (fase 3 del plan a 9).
    """

    async def _con_handicap(self, escena) -> None:
        """Bea y Carlos con hándicap en su perfil."""
        for user in (escena.bea, escena.carlos):
            user.update_handicap(14.2)
            await _save_user(escena.user_uow, user)

    @staticmethod
    def _fila(detalle, user):
        """La fila de ese jugador en la vista compartida."""
        return next(p for p in detalle.participants if p.participant_id == user.id.value)

    @pytest.mark.parametrize("lo_puso_quien_mira", [False, True], ids=["me-bloqueo", "le-bloquee"])
    async def test_g1_el_bloqueado_va_sin_user_id_ni_handicap(self, escena, lo_puso_quien_mira):
        """
        Given: quien mira es amigo de Bea y hay un bloqueo con Carlos (de un lado o del otro)
        When: ve la partida compartida
        Then: Carlos va con user_id y handicap a null; Bea, con los suyos
        """
        await self._con_handicap(escena)
        await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
        if lo_puso_quien_mira:
            await _block(escena.social_uow, escena.viewer.id, escena.carlos.id)
        else:
            await _block(escena.social_uow, escena.carlos.id, escena.viewer.id)

        detalle = await escena.ver()

        carlos = self._fila(detalle, escena.carlos)
        bea = self._fila(detalle, escena.bea)
        assert carlos.user_id is None
        assert carlos.handicap is None
        assert bea.user_id == escena.bea.id.value
        assert bea.handicap == 14.2

    async def test_g1_quien_la_jugo_ve_el_user_id_y_el_handicap_de_todos(self, escena):
        """
        Given: Bea jugó la partida y tiene un bloqueo con Carlos
        When: Bea la ve
        Then: Carlos va con su user_id y su hándicap: quien la jugó ve todo
        """
        await self._con_handicap(escena)
        await _block(escena.social_uow, escena.bea.id, escena.carlos.id)

        detalle = await escena.ver(escena.bea)

        carlos = self._fila(detalle, escena.carlos)
        assert carlos.user_id == escena.carlos.id.value
        assert carlos.handicap == 14.2


async def test_claimed_slot_name_never_reaches_an_outside_viewer(escena):
    """
    Given: Bea ocupó el hueco reservado «Juan Pérez» (un nombre de invitado), y quien mira
           es amigo de Bea; Bea también mira
    When: ven la partida compartida
    Then: al de fuera, Bea con su nombre pero sin el del hueco; a Bea, con él (ADR-066)
    """
    from dataclasses import replace

    from src.modules.quick_match.domain.value_objects.quick_match_participant import ClaimedSlot

    await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
    hueco = ClaimedSlot(ParticipantId.generate(), "Juan", "Pérez")
    escena.qm._participants = [
        replace(p, claimed_slot=hueco) if p.user_id == escena.bea.id else p
        for p in escena.qm.participants
    ]
    async with escena.qm_uow:
        await escena.qm_uow.quick_matches.update(escena.qm)

    de_fuera = await escena.ver()
    de_bea = await escena.ver(escena.bea)

    suya = next(p for p in de_fuera.participants if p.participant_id == escena.bea.id.value)
    propia = next(p for p in de_bea.participants if p.participant_id == escena.bea.id.value)
    assert suya.name == escena.bea.display_name
    assert suya.claimed is True and suya.slot_name is None
    assert propia.slot_name == "Juan Pérez"


async def test_hide_names_claimed_slot_id_is_null_for_outside_viewer(escena):
    """
    Given: Bea ocupó un hueco reservado; Ana (la creadora) ve su id en la fila de Bea, y
           quien mira de fuera es amigo de Bea
    When: el de fuera ve la partida compartida, y se tapa lo de fuera sobre la vista de Ana
    Then: `slot_id` null en los dos: el id del hueco es solo del creador (ADR-067)
    """
    from dataclasses import replace

    from src.modules.quick_match.application.use_cases.get_shared_quick_match_use_case import (
        GetSharedQuickMatchUseCase,
    )
    from src.modules.quick_match.domain.value_objects.quick_match_participant import ClaimedSlot

    await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
    hueco = ClaimedSlot(ParticipantId.generate(), "Juan", "Pérez")
    escena.qm._participants = [
        replace(p, claimed_slot=hueco) if p.user_id == escena.bea.id else p
        for p in escena.qm.participants
    ]
    async with escena.qm_uow:
        await escena.qm_uow.quick_matches.update(escena.qm)

    de_fuera = await escena.ver()
    de_ana = await escena.ver(escena.ana)
    antes = next(p for p in de_ana.participants if p.participant_id == escena.bea.id.value)
    assert antes.slot_id == hueco.slot_id.value
    GetSharedQuickMatchUseCase._hide_names(de_ana, escena.qm, set())

    assert all(p.slot_id is None for p in de_fuera.participants)
    assert all(p.slot_id is None for p in de_ana.participants)


async def test_shared_view_released_slot_is_false_even_for_creator(escena):
    """
    Given: un hueco que Ana (la creadora) liberó, que ella ve con `released` en el detalle; y
           quien mira de fuera es amigo de Bea
    When: Ana y el de fuera ven la partida compartida
    Then: `released` false para los dos: la compartida es de solo lectura, desde ella no se
          manda otro enlace (ADR-067)
    """
    from dataclasses import replace

    from src.modules.quick_match.domain.value_objects.quick_match_participant import (
        ReleasedClaim,
    )
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    await create_accepted_friendship(escena.social_uow, escena.viewer.id, escena.bea.id)
    liberado = ReleasedClaim(escena.carlos.id, ahora_utc_sin_zona())
    escena.qm._participants = [
        replace(p, reserved_for_link=True, released_claim=liberado) if p.is_guest else p
        for p in escena.qm.participants
    ]
    async with escena.qm_uow:
        await escena.qm_uow.quick_matches.update(escena.qm)

    detalle = await GetQuickMatchUseCase(
        escena.qm_uow,
        escena.user_uow,
        MatchPlayScoring(),
        ScoringCoverageService(),
        escena.golf_course_uow,
    ).execute(str(escena.qm.id.value), str(escena.ana.id.value))
    de_ana = await escena.ver(escena.ana)
    de_fuera = await escena.ver()

    assert [p.released for p in detalle.participants].count(True) == 1
    assert not any(p.released for p in de_ana.participants)
    assert not any(p.released for p in de_fuera.participants)
