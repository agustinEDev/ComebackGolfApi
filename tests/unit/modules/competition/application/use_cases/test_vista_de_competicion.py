"""
La vista de una competición, que antes armaba cada ruta por su cuenta (fase 5, PR 3a).

Tras una transición, un alta o una edición, la ruta volvía a leer la competición con
el repositorio y la pasaba por el mapper. La ficha además buscaba la invitación
pendiente de quien mira y hasta dónde ve los inscritos. Ahora lo hace este caso de
uso; la respuesta es la misma (V1-V6).
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from src.modules.competition.application.exceptions import CompetitionNotFoundError
from src.modules.competition.application.mappers.competition_mapper import CompetitionDTOMapper
from src.modules.competition.application.use_cases.vista_de_competicion_use_case import (
    VistaDeCompeticionUseCase,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.invitacion_pendiente import (
    InvitacionPendiente,
)
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.visibility import Visibility
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.asyncio

YO = UserId(uuid4())
CREADOR = UserId(uuid4())
PENDIENTE = InvitacionPendiente(InvitationId.generate(), ahora_utc_sin_zona() + timedelta(days=3))


def _competicion(estado=CompetitionStatus.ACTIVE):
    """Lo que leen la ficha y la regla de los inscritos, de una pública sin publicar."""
    return SimpleNamespace(
        id=CompetitionId(uuid4()),
        status=estado,
        visibility=Visibility.PUBLIC,
        stroke_play=None,
        is_creator=lambda quien: quien == CREADOR,
    )


def _uows(competicion, pendiente=None):
    """Las dos unidades de trabajo, la de competiciones con lo que la ficha pregunta."""
    uow = MagicMock()
    uow.__aenter__ = AsyncMock(return_value=uow)
    uow.__aexit__ = AsyncMock(return_value=False)
    uow.competitions.find_by_id = AsyncMock(return_value=competicion)
    uow.invitations.pendiente_de = AsyncMock(return_value=pendiente)
    uow.invitations.competiciones_con_invitacion_pendiente = AsyncMock(return_value=set())
    uow.invitations.tiene_invitacion_viva = AsyncMock(return_value=False)
    uow.enrollments.find_by_competition_and_status = AsyncMock(return_value=[])
    uow.enrollments.find_by_user_and_competition = AsyncMock(return_value=None)
    uow.team_assignments.find_by_competition = AsyncMock(return_value=None)
    user_uow = MagicMock()
    user_uow.__aenter__ = AsyncMock(return_value=user_uow)
    user_uow.__aexit__ = AsyncMock(return_value=False)
    return uow, user_uow


@pytest.fixture
def mapper(monkeypatch):
    """El mapper de siempre, sustituido: apunta con qué se le llama y devuelve un DTO."""
    llamadas = []

    async def _to_response_dto(
        competition, current_user_id, uow, user_uow=None, is_admin=False, **_kwargs
    ):
        llamadas.append((competition, current_user_id, uow, user_uow, is_admin))
        return SimpleNamespace(
            id=competition.id,
            user_enrollment_status=None,
            my_pending_invitation=None,
            enrolled_visibility=None,
        )

    monkeypatch.setattr(CompetitionDTOMapper, "to_response_dto", staticmethod(_to_response_dto))
    return llamadas


class TestDe:
    async def test_v1_de_una_competicion_da_el_dto_del_mapper(self, mapper):
        """Given una competición, When se pide su vista, Then es la del mapper con quien mira."""
        comp = _competicion()
        uow, user_uow = _uows(comp)

        dto = await VistaDeCompeticionUseCase(uow, user_uow).de(comp.id, YO, es_admin=True)

        assert dto.id == comp.id
        assert mapper == [(comp, YO, uow, user_uow, True)]
        uow.competitions.find_by_id.assert_awaited_once_with(comp.id)

    async def test_v2_de_una_que_no_existe_lanza_no_encontrada(self, mapper):
        """Given ninguna competición con ese id, When se pide su vista, Then CompetitionNotFoundError."""
        uow, user_uow = _uows(None)
        cid = CompetitionId(uuid4())

        with pytest.raises(CompetitionNotFoundError) as error:
            await VistaDeCompeticionUseCase(uow, user_uow).de(cid, YO)

        assert str(error.value) == f"No existe competición con ID {cid.value}"
        assert mapper == []


class TestFicha:
    async def test_v3_con_invitacion_que_se_puede_aceptar_la_ofrece(self, mapper):
        """Given una invitación pendiente en una ACTIVE, When mira la ficha, Then se le ofrece."""
        comp = _competicion()
        uow, user_uow = _uows(comp, pendiente=PENDIENTE)

        dto = await VistaDeCompeticionUseCase(uow, user_uow).ficha(comp.id, YO, email="yo@t.com")

        assert dto.my_pending_invitation.id == PENDIENTE.id.value
        assert dto.my_pending_invitation.expires_at == PENDIENTE.expires_at
        assert uow.invitations.pendiente_de.await_args.args[:3] == (YO, "yo@t.com", comp.id)

    async def test_v4_sin_invitacion_no_ofrece_nada(self, mapper):
        """Given sin invitación pendiente, When mira la ficha, Then no se le ofrece ninguna."""
        comp = _competicion()
        uow, user_uow = _uows(comp, pendiente=None)

        dto = await VistaDeCompeticionUseCase(uow, user_uow).ficha(comp.id, YO)

        assert dto.my_pending_invitation is None

    async def test_v4_ya_inscrito_no_se_le_ofrece_aceptar(self, mapper, monkeypatch):
        """Given una invitación pero ya inscrito, When mira la ficha, Then no se le ofrece."""
        comp = _competicion()
        uow, user_uow = _uows(comp, pendiente=PENDIENTE)
        original = CompetitionDTOMapper.to_response_dto

        async def _inscrito(*args, **kwargs):
            dto = await original(*args, **kwargs)
            dto.user_enrollment_status = "REQUESTED"
            return dto

        monkeypatch.setattr(CompetitionDTOMapper, "to_response_dto", staticmethod(_inscrito))

        dto = await VistaDeCompeticionUseCase(uow, user_uow).ficha(comp.id, YO)

        assert dto.my_pending_invitation is None

    @pytest.mark.parametrize(
        ("quien", "es_admin", "esperado"),
        [(CREADOR, False, "ALL"), (YO, True, "ALL"), (YO, False, "FRIENDS")],
        ids=["creador", "admin", "ajeno"],
    )
    async def test_v5_lo_que_ve_de_los_inscritos(self, mapper, quien, es_admin, esperado):
        """Given quien mira una pública sin publicar, When abre la ficha, Then ve lo de la regla."""
        comp = _competicion()
        uow, user_uow = _uows(comp)

        dto = await VistaDeCompeticionUseCase(uow, user_uow).ficha(
            comp.id, quien, es_admin=es_admin
        )

        assert dto.enrolled_visibility == esperado

    async def test_v5_ajeno_con_invitacion_no_vuelve_a_preguntar_por_ella(self, mapper):
        """Given la invitación ya leída, When se calcula el alcance, Then no se pregunta otra vez."""
        comp = _competicion(estado=CompetitionStatus.CLOSED)
        uow, user_uow = _uows(comp, pendiente=PENDIENTE)

        await VistaDeCompeticionUseCase(uow, user_uow).ficha(comp.id, YO)

        uow.invitations.competiciones_con_invitacion_pendiente.assert_not_called()

    @pytest.mark.parametrize("es_admin", [True, False])
    async def test_v1_la_ficha_pide_al_mapper_lo_mismo_que_de(self, mapper, es_admin):
        """Given quien mira, When abre la ficha, Then el mapper recibe quién es y si es admin."""
        comp = _competicion()
        uow, user_uow = _uows(comp)

        await VistaDeCompeticionUseCase(uow, user_uow).ficha(comp.id, YO, es_admin=es_admin)

        assert mapper == [(comp, YO, uow, user_uow, es_admin)]

    async def test_v6_ficha_de_una_que_no_existe_lanza_no_encontrada(self, mapper):
        """Given ninguna competición con ese id, When se pide la ficha, Then CompetitionNotFoundError."""
        uow, user_uow = _uows(None)

        with pytest.raises(CompetitionNotFoundError):
            await VistaDeCompeticionUseCase(uow, user_uow).ficha(CompetitionId(uuid4()), YO)


class TestDeVarias:
    @pytest.mark.parametrize("es_admin", [True, False])
    async def test_l8_de_varias_da_los_dto_del_mapper_de_listados(self, monkeypatch, es_admin):
        """Given varias competiciones, When se pide su vista, Then es la de `to_response_dtos` con quien mira."""
        llamadas = []

        async def _to_response_dtos(
            competitions, current_user_id, uow, user_uow=None, is_admin=False
        ):
            llamadas.append((competitions, current_user_id, uow, user_uow, is_admin))
            return ["dto"] * len(competitions)

        monkeypatch.setattr(
            CompetitionDTOMapper, "to_response_dtos", staticmethod(_to_response_dtos)
        )
        comps = [_competicion(), _competicion()]
        uow, user_uow = _uows(None)

        from src.modules.competition.application.services.listado_de_competiciones import (
            ListadoDeCompeticiones,
        )

        dtos = await VistaDeCompeticionUseCase(uow, user_uow).de_varias(
            ListadoDeCompeticiones(comps), YO, es_admin=es_admin
        )

        assert dtos == ["dto", "dto"]
        assert llamadas == [(comps, YO, uow, user_uow, es_admin)]
        uow.__aenter__.assert_awaited()
        user_uow.__aenter__.assert_awaited()


class TestDeVariasConSusSolicitudes:
    async def test_mixed_whole_and_limited_cards_keep_the_listing_order(self, monkeypatch):
        """
        Given: un listado con una entera, una solicitud y otra entera, en ese orden (ADR-066)
        When: se pide su vista
        Then: en el mismo orden, la del medio reducida, sin volver a aplicar la regla
        """
        from src.modules.competition.application.dto.competition_dto import (
            LimitedCompetitionCardDTO,
        )
        from src.modules.competition.application.services.listado_de_competiciones import (
            ListadoDeCompeticiones,
        )

        monkeypatch.setattr(
            CompetitionDTOMapper,
            "to_response_dtos",
            staticmethod(lambda competitions, *_a, **_k: _dtos(competitions)),
        )
        primera, pedida, ultima = _competicion(), _tarjeta(), _competicion()
        solicitud = SimpleNamespace(
            status=SimpleNamespace(value="REQUESTED"), id=SimpleNamespace(value=uuid4())
        )
        uow, user_uow = _uows(None)
        uow.enrollments.find_by_user = AsyncMock(side_effect=AssertionError)
        organizador = SimpleNamespace(id=pedida.creator_id, display_name="Anita")
        user_uow.users.find_by_ids = AsyncMock(return_value=[organizador])
        listadas = ListadoDeCompeticiones([primera, pedida, ultima], {pedida.id: solicitud})

        dtos = await VistaDeCompeticionUseCase(uow, user_uow).de_varias(listadas, YO)

        assert dtos[0] == primera.id and dtos[2] == ultima.id
        assert isinstance(dtos[1], LimitedCompetitionCardDTO)
        assert (dtos[1].id, dtos[1].organizer_name) == (pedida.id.value, "Anita")
        assert dtos[1].my_enrollment_id == solicitud.id.value


async def _dtos(competitions):
    return [c.id for c in competitions]


def _tarjeta():
    """Un privado con lo que pinta la tarjeta reducida."""
    from datetime import date

    return SimpleNamespace(
        id=CompetitionId(uuid4()),
        creator_id=UserId(uuid4()),
        name="Copa",
        dates=SimpleNamespace(start_date=date(2027, 1, 1), end_date=date(2027, 1, 2)),
        tournament_type=SimpleNamespace(value="RYDER_CUP"),
        status=CompetitionStatus.ACTIVE,
        visibility=Visibility.PRIVATE,
    )


class TestFichaDeUnaPrivada:
    async def test_outsider_gets_not_found_and_an_on_hold_invitee_sees_it(self, mapper):
        """
        Given: un privado; un ajeno sin nada y otro con una invitación en espera (ON_HOLD)
        When: miran la ficha
        Then: al ajeno, CompetitionNotFoundError; al de la invitación en espera, la ficha
        """
        from src.modules.competition.application.exceptions import CompetitionNotFoundError

        comp = _competicion()
        comp.visibility = Visibility.PRIVATE
        uow, user_uow = _uows(comp)

        with pytest.raises(CompetitionNotFoundError):
            await VistaDeCompeticionUseCase(uow, user_uow).ficha(comp.id, YO)
        uow.invitations.tiene_invitacion_viva = AsyncMock(return_value=True)
        dto = await VistaDeCompeticionUseCase(uow, user_uow).ficha(comp.id, YO)

        assert dto.id == comp.id

    async def test_a_pending_invitation_already_read_is_not_read_again(self, mapper):
        """
        Given: un privado y la invitación pendiente de quien mira (la ficha ya la lee)
        When: mira la ficha
        Then: la ve sin volver a pedir sus invitaciones vivas y en espera
        """
        comp = _competicion()
        comp.visibility = Visibility.PRIVATE
        uow, user_uow = _uows(comp, pendiente=PENDIENTE)

        await VistaDeCompeticionUseCase(uow, user_uow).ficha(comp.id, YO)

        uow.invitations.tiene_invitacion_viva.assert_not_awaited()


class TestLaReglaAntesDeAbrirYDeMontar:
    async def test_outsider_neither_opens_the_enrollment_nor_builds_the_card(
        self, mapper, monkeypatch
    ):
        """
        Given: un privado programado para abrir sus inscripciones; un ajeno sin nada
        When: mira la ficha
        Then: CompetitionNotFoundError sin abrirlas ni montar la ficha: la regla va antes
        """
        from src.modules.competition.application.exceptions import CompetitionNotFoundError
        from src.modules.competition.application.use_cases import (
            vista_de_competicion_use_case as caso,
        )

        abiertas: list = []

        async def abre(competiciones, *_args, **_kwargs):
            abiertas.extend(competiciones)

        monkeypatch.setattr(caso.EnrollmentOpener, "abrir_las_que_toquen", abre)
        comp = _competicion()
        comp.visibility = Visibility.PRIVATE
        uow, user_uow = _uows(comp)
        uow.enrollments.find_by_user_and_competition = AsyncMock(return_value=None)

        with pytest.raises(CompetitionNotFoundError):
            await VistaDeCompeticionUseCase(uow, user_uow).ficha(comp.id, YO)

        assert (abiertas, mapper) == ([], [])

    async def test_who_sees_it_opens_it_and_its_enrolment_is_read_once(self, mapper, monkeypatch):
        """
        Given: un privado y su inscripción aprobada
        When: mira la ficha
        Then: se abre si le toca y se monta, con su inscripción leída una sola vez
        """
        from src.modules.competition.application.use_cases import (
            vista_de_competicion_use_case as caso,
        )
        from src.modules.competition.domain.value_objects.enrollment_status import (
            EnrollmentStatus,
        )

        abiertas: list = []

        async def abre(competiciones, *_args, **_kwargs):
            abiertas.extend(competiciones)

        monkeypatch.setattr(caso.EnrollmentOpener, "abrir_las_que_toquen", abre)
        comp = _competicion()
        comp.visibility = Visibility.PRIVATE
        uow, user_uow = _uows(comp)
        uow.enrollments.find_by_user_and_competition = AsyncMock(
            return_value=SimpleNamespace(status=EnrollmentStatus.APPROVED)
        )

        await VistaDeCompeticionUseCase(uow, user_uow).ficha(comp.id, YO)

        assert abiertas == [comp]
        assert uow.enrollments.find_by_user_and_competition.await_count == 1
