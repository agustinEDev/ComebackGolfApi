"""Tests para AdminDeleteUserUseCase."""

from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from src.modules.user.application.use_cases.admin_delete_user_use_case import (
    AdminDeleteUserUseCase,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import UserNotFoundError
from src.modules.user.domain.exceptions import UserHasActivityException
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)

pytestmark = pytest.mark.asyncio

ADMIN = "admin-id"


def _make_uow_mock(**repo_attrs):
    """Crea un UoW mock cuyo __aenter__/__aexit__ funcionan como context manager."""
    uow = MagicMock()
    uow.__aenter__ = AsyncMock(return_value=uow)
    uow.__aexit__ = AsyncMock(return_value=False)
    for name, repo in repo_attrs.items():
        setattr(uow, name, repo)
    return uow


class TestAdminDeleteUserUseCase:
    @pytest.fixture
    def user_uow(self):
        return InMemoryUnitOfWork()

    @pytest.fixture
    async def existing_user(self, user_uow):
        user = User.create(
            first_name="Carlos",
            last_name="Ruiz",
            email_str="carlos@test.com",
            plain_password="SecureP@ssw0rd123",
        )
        async with user_uow:
            await user_uow.users.save(user)
        return user

    def _make_use_case(
        self,
        user_uow,
        competitions_created=0,
        has_scores=False,
        quick_match_created=False,
        golf_courses_created=0,
        capitanea_un_draft=False,
        juega_una_partida=False,
        inscrito_en_una_viva=False,
        emparejado_en_un_partido=False,
    ):
        competitions_repo = AsyncMock()
        competitions_repo.count_by_creator = AsyncMock(return_value=competitions_created)
        hole_scores_repo = AsyncMock()
        hole_scores_repo.exists_by_player = AsyncMock(return_value=has_scores)
        drafts_repo = AsyncMock()
        drafts_repo.exists_by_captain = AsyncMock(return_value=capitanea_un_draft)
        partidas_repo = AsyncMock()
        partidas_repo.existe_con_jugador = AsyncMock(return_value=juega_una_partida)
        enrollments_repo = AsyncMock()
        enrollments_repo.exists_approved_in_unfinished_competition = AsyncMock(
            return_value=inscrito_en_una_viva
        )
        matches_repo = AsyncMock()
        matches_repo.exists_with_player_in_unfinished_competition = AsyncMock(
            return_value=emparejado_en_un_partido
        )
        competition_uow = _make_uow_mock(
            competitions=competitions_repo,
            hole_scores=hole_scores_repo,
            drafts=drafts_repo,
            partidas=partidas_repo,
            enrollments=enrollments_repo,
            matches=matches_repo,
        )

        quick_matches_repo = AsyncMock()
        quick_matches_repo.exists_created_by = AsyncMock(return_value=quick_match_created)
        quick_match_uow = _make_uow_mock(quick_matches=quick_matches_repo)

        golf_courses_repo = AsyncMock()
        golf_courses_repo.count_by_creator = AsyncMock(return_value=golf_courses_created)
        golf_course_uow = _make_uow_mock(golf_courses=golf_courses_repo)

        return AdminDeleteUserUseCase(
            user_uow, competition_uow, quick_match_uow, golf_course_uow, security_audit=Mock()
        )

    async def test_once_deleted_their_trashed_quick_matches_are_purged(
        self, user_uow, existing_user
    ):
        """
        Given una cuenta que se borra
        When el borrado ya esta hecho
        Then se pide la limpieza de sus partidas rapidas que quedan «tiradas por
        todos» (26 nov 2026), con SU id y despues de borrarla: mientras exista,
        sigue contando como jugador
        """
        llamadas: list[tuple[str, bool]] = []

        class _Limpieza:
            async def execute(self, gone_player_id: str) -> int:
                async with user_uow:
                    sigue = await user_uow.users.find_by_id(existing_user.id) is not None
                llamadas.append((gone_player_id, sigue))
                return 2

        use_case = AdminDeleteUserUseCase(
            user_uow,
            Mock(),
            Mock(),
            Mock(),
            security_audit=Mock(),
            quick_match_purge=_Limpieza(),
        )
        use_case._collect_activity_reasons = AsyncMock(return_value=[])

        await use_case.execute(str(existing_user.id.value), actor_user_id=ADMIN)

        assert llamadas == [(str(existing_user.id.value), False)]

    async def test_a_failing_purge_does_not_undo_the_deletion(self, user_uow, existing_user):
        class _LimpiezaRota:
            async def execute(self, gone_player_id: str) -> int:
                raise RuntimeError("sin base de datos")

        use_case = AdminDeleteUserUseCase(
            user_uow,
            Mock(),
            Mock(),
            Mock(),
            security_audit=Mock(),
            quick_match_purge=_LimpiezaRota(),
        )
        use_case._collect_activity_reasons = AsyncMock(return_value=[])

        await use_case.execute(str(existing_user.id.value), actor_user_id=ADMIN)

        async with user_uow:
            assert await user_uow.users.find_by_id(existing_user.id) is None

    async def test_deletes_user_with_no_activity(self, user_uow, existing_user):
        use_case = self._make_use_case(user_uow)
        await use_case.execute(str(existing_user.id.value), actor_user_id=ADMIN)

        async with user_uow:
            assert await user_uow.users.find_by_id(existing_user.id) is None

    async def test_blocks_delete_when_user_created_competitions(self, user_uow, existing_user):
        use_case = self._make_use_case(user_uow, competitions_created=2)

        with pytest.raises(UserHasActivityException) as exc_info:
            await use_case.execute(str(existing_user.id.value), actor_user_id=ADMIN)
        assert "2 competition(s)" in str(exc_info.value)

        async with user_uow:
            assert await user_uow.users.find_by_id(existing_user.id) is not None

    async def test_blocks_delete_when_user_has_hole_scores(self, user_uow, existing_user):
        use_case = self._make_use_case(user_uow, has_scores=True)

        with pytest.raises(UserHasActivityException):
            await use_case.execute(str(existing_user.id.value), actor_user_id=ADMIN)

    async def test_blocks_delete_when_user_created_quick_match(self, user_uow, existing_user):
        use_case = self._make_use_case(user_uow, quick_match_created=True)

        with pytest.raises(UserHasActivityException):
            await use_case.execute(str(existing_user.id.value), actor_user_id=ADMIN)

    async def test_blocks_delete_when_user_requested_golf_course(self, user_uow, existing_user):
        use_case = self._make_use_case(user_uow, golf_courses_created=1)

        with pytest.raises(UserHasActivityException):
            await use_case.execute(str(existing_user.id.value), actor_user_id=ADMIN)

    async def test_raises_not_found_before_checking_activity(self, user_uow):
        from uuid import uuid4

        use_case = self._make_use_case(user_uow)
        with pytest.raises(UserNotFoundError):
            await use_case.execute(str(uuid4()), actor_user_id=ADMIN)

    @pytest.mark.asyncio
    async def test_blocks_delete_when_user_plays_a_tee_group(self, user_uow, existing_user):
        """
        Given: un usuario que juega una partida de stroke play (#251, PR 4)
        When: un administrador intenta borrarlo
        Then: se le dice que tiene actividad: la clave ajena (RESTRICT) no lo dejaría
        """
        use_case = self._make_use_case(user_uow, juega_una_partida=True)

        with pytest.raises(UserHasActivityException) as error:
            await use_case.execute(str(existing_user.id.value), actor_user_id=ADMIN)

        assert "tee group" in str(error.value).lower()
        async with user_uow:
            assert await user_uow.users.find_by_id(existing_user.id) is not None

    async def test_blocks_delete_when_user_captains_a_draft(self, user_uow, existing_user):
        """
        Given: un usuario que capitanea una sala de draft
        When: un administrador intenta borrarlo
        Then: se le dice que tiene actividad, y no se estrella contra la clave ajena
        """
        use_case = self._make_use_case(user_uow, capitanea_un_draft=True)

        with pytest.raises(UserHasActivityException) as error:
            await use_case.execute(str(existing_user.id.value), actor_user_id=ADMIN)

        assert "draft" in str(error.value).lower()
        async with user_uow:
            assert await user_uow.users.find_by_id(existing_user.id) is not None

    async def test_blocks_delete_when_user_is_enrolled_in_an_unfinished_competition(
        self, user_uow, existing_user
    ):
        """
        Given: un usuario inscrito (aprobado) en una competición sin terminar, sin golpes
        When: un administrador intenta borrarlo
        Then: se le dice que tiene actividad: borrarlo dejaría un hueco en los equipos
        """
        use_case = self._make_use_case(user_uow, inscrito_en_una_viva=True)

        with pytest.raises(UserHasActivityException) as error:
            await use_case.execute(str(existing_user.id.value), actor_user_id=ADMIN)

        assert "enrolled" in str(error.value).lower()
        async with user_uow:
            assert await user_uow.users.find_by_id(existing_user.id) is not None

    async def test_blocks_delete_when_user_is_paired_in_a_match(self, user_uow, existing_user):
        """
        Given: un usuario emparejado en un partido, todavía sin golpes
        When: un administrador intenta borrarlo
        Then: se le dice que tiene actividad: el partido se quedaría con un jugador fantasma
        """
        use_case = self._make_use_case(user_uow, emparejado_en_un_partido=True)

        with pytest.raises(UserHasActivityException) as error:
            await use_case.execute(str(existing_user.id.value), actor_user_id=ADMIN)

        assert "match" in str(error.value).lower()
        async with user_uow:
            assert await user_uow.users.find_by_id(existing_user.id) is not None

    async def test_delete_reads_the_activity_with_the_row_locked(self, user_uow, existing_user):
        """
        Given: una cuenta sin actividad
        When: un administrador la borra
        Then: la actividad se lee DESPUÉS de bloquear su fila, en la misma transacción que
              la borra (algo creado entretanto cuenta)
        """
        orden: list[str] = []
        bloquea = user_uow.users.find_by_id_for_update

        async def con_bloqueo(user_id):
            orden.append("bloqueo")
            return await bloquea(user_id)

        async def motivos(user_id):
            orden.append("motivos")
            return []

        use_case = self._make_use_case(user_uow)
        user_uow.users.find_by_id_for_update = con_bloqueo
        use_case._collect_activity_reasons = AsyncMock(side_effect=motivos)

        await use_case.execute(str(existing_user.id.value), actor_user_id=ADMIN)

        assert orden == ["bloqueo", "motivos"]

    async def test_delete_with_a_late_foreign_key_raises_has_activity(
        self, user_uow, existing_user
    ):
        """
        Given: una cuenta sin motivos conocidos que otra fila aún referencia
        When: un administrador la borra y el borrado choca con la clave ajena
        Then: UserHasActivityException (409, que la desactive), no un error del servidor;
              no se apunta ningún borrado
        """
        from src.modules.user.domain.errors.user_errors import UserStillReferencedError

        auditoria = Mock()
        use_case = self._make_use_case(user_uow)
        use_case._security_audit = auditoria
        user_uow.users.delete_by_id_now = AsyncMock(
            side_effect=UserStillReferencedError("referenced")
        )

        with pytest.raises(UserHasActivityException):
            await use_case.execute(str(existing_user.id.value), actor_user_id=ADMIN)

        auditoria.log_account_deleted_by_admin.assert_not_called()
