"""Tests de integración para /api/v1/admin/* (panel de administración)."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from tests.conftest import (
    activate_competition,
    create_authenticated_user,
    create_competition,
    create_golf_course,
    set_auth_cookies,
    sql_en_la_bd_de_test,
)


async def _make_admin(email: str) -> None:
    from main import app as fastapi_app
    from src.config.dependencies import get_db_session

    db_session_override = fastapi_app.dependency_overrides[get_db_session]
    async for session in db_session_override():
        try:
            await session.execute(
                text("UPDATE users SET is_admin = true WHERE email = :email"),
                {"email": email},
            )
            await session.commit()
            break
        finally:
            await session.close()


class TestAdminStats:
    @pytest.mark.asyncio
    async def test_non_admin_cannot_get_stats_returns_403(self, client: AsyncClient):
        user = await create_authenticated_user(
            client, "notadmin_stats@test.com", "P@ssw0rd123!", "Not", "Admin"
        )
        response = await client.get("/api/v1/admin/stats", cookies=user["cookies"])
        assert response.status_code == 403

    @pytest.mark.asyncio
    async def test_admin_gets_stats(self, client: AsyncClient):
        admin = await create_authenticated_user(
            client, "admin_stats@test.com", "AdminPass123!", "Admin", "Stats"
        )
        await _make_admin("admin_stats@test.com")

        response = await client.get("/api/v1/admin/stats", cookies=admin["cookies"])
        assert response.status_code == 200
        data = response.json()
        assert "total_users" in data
        assert data["total_users"] >= 1
        assert "total_competitions" in data
        assert "total_quick_matches" in data
        assert "total_golf_courses_approved" in data
        assert "total_golf_courses_pending" in data


class TestAdminListUsers:
    @pytest.mark.asyncio
    async def test_non_admin_cannot_list_users_returns_403(self, client: AsyncClient):
        user = await create_authenticated_user(
            client, "notadmin_list@test.com", "P@ssw0rd123!", "Not", "Admin"
        )
        response = await client.get("/api/v1/admin/users", cookies=user["cookies"])
        assert response.status_code == 403

    @pytest.mark.asyncio
    async def test_admin_lists_and_searches_users(self, client: AsyncClient):
        admin = await create_authenticated_user(
            client, "admin_list@test.com", "AdminPass123!", "Admin", "List"
        )
        await _make_admin("admin_list@test.com")
        await create_authenticated_user(
            client, "findable_target@test.com", "P@ssw0rd123!", "Findable", "Target"
        )

        response = await client.get(
            "/api/v1/admin/users", params={"search": "findable_target"}, cookies=admin["cookies"]
        )
        assert response.status_code == 200
        data = response.json()
        assert data["total_count"] == 1
        assert data["users"][0]["email"] == "findable_target@test.com"


class TestAdminUpdateUser:
    @pytest.mark.asyncio
    async def test_admin_updates_user(self, client: AsyncClient):
        admin = await create_authenticated_user(
            client, "admin_update@test.com", "AdminPass123!", "Admin", "Update"
        )
        await _make_admin("admin_update@test.com")
        target = await create_authenticated_user(
            client, "target_update@test.com", "P@ssw0rd123!", "Target", "User"
        )

        response = await client.put(
            f"/api/v1/admin/users/{target['user']['id']}",
            json={"first_name": "Renamed", "handicap": 15.3},
            cookies=admin["cookies"],
        )
        assert response.status_code == 200
        data = response.json()
        assert data["first_name"] == "Renamed"
        assert data["handicap"] == 15.3

    @pytest.mark.asyncio
    async def test_admin_update_duplicate_email_returns_409(self, client: AsyncClient):
        admin = await create_authenticated_user(
            client, "admin_dup@test.com", "AdminPass123!", "Admin", "Dup"
        )
        await _make_admin("admin_dup@test.com")
        await create_authenticated_user(
            client, "already_taken@test.com", "P@ssw0rd123!", "Taken", "User"
        )
        target = await create_authenticated_user(
            client, "target_dup@test.com", "P@ssw0rd123!", "Target", "User"
        )

        response = await client.put(
            f"/api/v1/admin/users/{target['user']['id']}",
            json={"email": "already_taken@test.com"},
            cookies=admin["cookies"],
        )
        assert response.status_code == 409
        # Con su código, para que la app lo diga en su idioma (probador de la release)
        assert response.json()["error_code"] == "EMAIL_ALREADY_IN_USE"

    @pytest.mark.asyncio
    async def test_non_admin_cannot_update_user_returns_403(self, client: AsyncClient):
        user = await create_authenticated_user(
            client, "notadmin_update@test.com", "P@ssw0rd123!", "Not", "Admin"
        )
        target = await create_authenticated_user(
            client, "target_notadmin@test.com", "P@ssw0rd123!", "Target", "User"
        )
        response = await client.put(
            f"/api/v1/admin/users/{target['user']['id']}",
            json={"first_name": "Hacked"},
            cookies=user["cookies"],
        )
        assert response.status_code == 403


class TestAdminSetUserActive:
    @pytest.mark.asyncio
    async def test_admin_deactivates_and_blocks_login(self, client: AsyncClient):
        admin = await create_authenticated_user(
            client, "admin_deact@test.com", "AdminPass123!", "Admin", "Deact"
        )
        await _make_admin("admin_deact@test.com")
        target = await create_authenticated_user(
            client, "target_deact@test.com", "P@ssw0rd123!", "Target", "User"
        )

        response = await client.put(
            f"/api/v1/admin/users/{target['user']['id']}/active",
            json={"is_active": False},
            cookies=admin["cookies"],
        )
        assert response.status_code == 204

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"email": "target_deact@test.com", "password": "P@ssw0rd123!"},
            headers={"X-Test-Client-ID": f"login-{uuid.uuid4()}"},
        )
        assert login_response.status_code == 403

    @pytest.mark.asyncio
    async def test_admin_reactivates_user(self, client: AsyncClient):
        admin = await create_authenticated_user(
            client, "admin_react@test.com", "AdminPass123!", "Admin", "React"
        )
        await _make_admin("admin_react@test.com")
        target = await create_authenticated_user(
            client, "target_react@test.com", "P@ssw0rd123!", "Target", "User"
        )

        await client.put(
            f"/api/v1/admin/users/{target['user']['id']}/active",
            json={"is_active": False},
            cookies=admin["cookies"],
        )
        response = await client.put(
            f"/api/v1/admin/users/{target['user']['id']}/active",
            json={"is_active": True},
            cookies=admin["cookies"],
        )
        assert response.status_code == 204

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"email": "target_react@test.com", "password": "P@ssw0rd123!"},
            headers={"X-Test-Client-ID": f"login-{uuid.uuid4()}"},
        )
        assert login_response.status_code == 200


class TestAdminDeleteUser:
    @pytest.mark.asyncio
    async def test_admin_deletes_clean_user(self, client: AsyncClient):
        admin = await create_authenticated_user(
            client, "admin_delete@test.com", "AdminPass123!", "Admin", "Delete"
        )
        await _make_admin("admin_delete@test.com")
        target = await create_authenticated_user(
            client, "target_delete@test.com", "P@ssw0rd123!", "Target", "User"
        )

        response = await client.delete(
            f"/api/v1/admin/users/{target['user']['id']}", cookies=admin["cookies"]
        )
        assert response.status_code == 204

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"email": "target_delete@test.com", "password": "P@ssw0rd123!"},
            headers={"X-Test-Client-ID": f"login-{uuid.uuid4()}"},
        )
        assert login_response.status_code == 401

        # Anonimizada, no borrada (2 dic 2026): sale en el panel como «Jugador eliminado»,
        # y ni se reactiva ni se vuelve a borrar
        set_auth_cookies(client, admin["cookies"])
        listado = await client.get("/api/v1/admin/users", params={"search": "Jugador eliminado"})
        [fila] = [u for u in listado.json()["users"] if u["id"] == target["user"]["id"]]
        assert fila["is_anonymized"] is True and fila["is_active"] is False
        reactivar = await client.put(
            f"/api/v1/admin/users/{target['user']['id']}/active", json={"is_active": True}
        )
        assert reactivar.status_code == 409, reactivar.text
        assert reactivar.json()["error_code"] == "ACCOUNT_ANONYMIZED"
        editar = await client.put(
            f"/api/v1/admin/users/{target['user']['id']}", json={"first_name": "Otra"}
        )
        assert editar.status_code == 409, editar.text
        otra_vez = await client.delete(f"/api/v1/admin/users/{target['user']['id']}")
        assert otra_vez.status_code == 404

    @pytest.mark.asyncio
    async def test_admin_deletes_user_with_a_pending_request_withdraws_it(
        self, client: AsyncClient
    ):
        """
        Given: un usuario con su solicitud pendiente por un enlace con aprobación
        When: un admin borra su cuenta
        Then: 204 y la solicitud retirada (CANCELLED): no la retiene (11 dic 2026)
        """
        from tests.integration.api.v1.test_borrar_la_cuenta_con_solicitudes_endpoints import (
            _solicitud_de,
        )

        admin = await create_authenticated_user(
            client, "admin_delete_req@test.com", "AdminPass123!", "Admin", "Delete"
        )
        await _make_admin("admin_delete_req@test.com")
        luis = await create_authenticated_user(
            client, "luis_delete_req@test.com", "P@ssw0rd123!", "Luis", "Org"
        )
        target = await create_authenticated_user(
            client, "target_delete_req@test.com", "P@ssw0rd123!", "Target", "Pide"
        )
        torneo, _enlace = await _solicitud_de(client, luis, target)

        response = await client.delete(
            f"/api/v1/admin/users/{target['user']['id']}", cookies=admin["cookies"]
        )

        assert response.status_code == 204, response.text
        estado = await sql_en_la_bd_de_test(
            "select status from enrollments where competition_id = :c and user_id = :u",
            c=torneo["id"],
            u=target["user"]["id"],
        )
        assert estado.scalar() == "CANCELLED"

    async def test_non_admin_cannot_delete_user_returns_403(self, client: AsyncClient):
        user = await create_authenticated_user(
            client, "notadmin_delete@test.com", "P@ssw0rd123!", "Not", "Admin"
        )
        target = await create_authenticated_user(
            client, "target_notadmin_delete@test.com", "P@ssw0rd123!", "Target", "User"
        )
        response = await client.delete(
            f"/api/v1/admin/users/{target['user']['id']}", cookies=user["cookies"]
        )
        assert response.status_code == 403

    @pytest.mark.asyncio
    async def test_admin_delete_with_a_requested_course_anonymizes_it(self, client: AsyncClient):
        """Un campo pedido ya no bloquea (2 dic 2026): la cuenta se anonimiza y el campo
        sigue a su nombre (golf_courses.creator_id sin ON DELETE: nada se borra de users)."""
        admin = await create_authenticated_user(
            client, "admin_delete_blocked@test.com", "AdminPass123!", "Admin", "Blocked"
        )
        await _make_admin("admin_delete_blocked@test.com")
        target = await create_authenticated_user(
            client, "target_delete_blocked@test.com", "P@ssw0rd123!", "Target", "User"
        )

        campo = await create_golf_course(client, target["cookies"])

        set_auth_cookies(client, admin["cookies"])
        response = await client.delete(f"/api/v1/admin/users/{target['user']['id']}")
        assert response.status_code == 204, response.text

        list_response = await client.get(
            "/api/v1/admin/users", params={"search": "target_delete_blocked"}
        )
        assert list_response.json()["total_count"] == 0
        assert campo["id"]

    @pytest.mark.asyncio
    async def test_admin_delete_organizing_a_live_competition_is_409(self, client: AsyncClient):
        """Organiza un torneo sin terminar: 409 ACCOUNT_IN_ACTIVE_COMPETITION con el torneo,
        y la cuenta sigue igual (2 dic 2026)."""
        admin = await create_authenticated_user(
            client, "admin_delete_live@test.com", "AdminPass123!", "Admin", "Live"
        )
        await _make_admin("admin_delete_live@test.com")
        target = await create_authenticated_user(
            client, "target_delete_live@test.com", "P@ssw0rd123!", "Target", "User"
        )
        competicion = await create_competition(client, target["cookies"])

        set_auth_cookies(client, admin["cookies"])
        response = await client.delete(f"/api/v1/admin/users/{target['user']['id']}")

        assert response.status_code == 409, response.text
        assert response.json()["error_code"] == "ACCOUNT_IN_ACTIVE_COMPETITION"
        assert response.json()["blocking"] == [
            {
                "type": "competition",
                "id": competicion["id"],
                "name": competicion["name"],
                "role": "organizer",
            }
        ]
        list_response = await client.get(
            "/api/v1/admin/users", params={"search": "target_delete_live"}
        )
        assert list_response.json()["total_count"] == 1

    @pytest.mark.asyncio
    async def test_admin_deletes_user_with_received_invitation(self, client: AsyncClient):
        """Una invitación recibida (sin responder) NO bloquea el borrado (regresión #154):
        no es una inscripción. La invitación, que lleva su correo, se borra con sus datos
        personales (2 dic 2026)."""
        admin = await create_authenticated_user(
            client, "admin_del_inv@test.com", "AdminPass123!", "Admin", "Inv"
        )
        await _make_admin("admin_del_inv@test.com")
        inviter = await create_authenticated_user(
            client, "inviter_del_inv@test.com", "P@ssw0rd123!", "Inviter", "User"
        )
        target = await create_authenticated_user(
            client, "target_del_inv@test.com", "P@ssw0rd123!", "Target", "User"
        )

        competition = await create_competition(client, inviter["cookies"])
        await activate_competition(client, inviter["cookies"], competition["id"])

        set_auth_cookies(client, inviter["cookies"])
        invitation_response = await client.post(
            f"/api/v1/competitions/{competition['id']}/invitations",
            json={"invitee_user_id": target["user"]["id"]},
        )
        assert invitation_response.status_code == 201, invitation_response.text

        set_auth_cookies(client, admin["cookies"])
        response = await client.delete(f"/api/v1/admin/users/{target['user']['id']}")
        assert response.status_code == 204, response.text

        list_response = await client.get("/api/v1/admin/users", params={"search": "target_del_inv"})
        assert list_response.json()["total_count"] == 0

    @pytest.mark.asyncio
    async def test_admin_cannot_delete_own_account(self, client: AsyncClient):
        admin = await create_authenticated_user(
            client, "admin_self_delete@test.com", "AdminPass123!", "Admin", "Self"
        )
        await _make_admin("admin_self_delete@test.com")

        response = await client.delete(
            f"/api/v1/admin/users/{admin['user']['id']}", cookies=admin["cookies"]
        )
        assert response.status_code == 400


class TestAdminSelfDeactivationGuard:
    @pytest.mark.asyncio
    async def test_admin_cannot_deactivate_own_account(self, client: AsyncClient):
        admin = await create_authenticated_user(
            client, "admin_self_deact@test.com", "AdminPass123!", "Admin", "SelfDeact"
        )
        await _make_admin("admin_self_deact@test.com")

        response = await client.put(
            f"/api/v1/admin/users/{admin['user']['id']}/active",
            json={"is_active": False},
            cookies=admin["cookies"],
        )
        assert response.status_code == 400
