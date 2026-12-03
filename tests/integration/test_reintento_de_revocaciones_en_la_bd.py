"""
El reintento de las revocaciones de Apple contra la base de datos de verdad (ADR-060,
PR 7a): `find_vencidas` con `next_attempt_at`, el tope de intentos y `SKIP LOCKED`, y una
vuelta que revoca, apunta el fallo con su espera y deja las agotadas. Apple, falso.
"""

import contextlib
from datetime import datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from main import app as fastapi_app
from src.config.dependencies import get_db_session
from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
)
from src.modules.user.application.services.reintenta_las_revocaciones import (
    ReintentaLasRevocaciones,
)
from src.modules.user.domain.entities.revocacion_pendiente import (
    MAXIMO_DE_INTENTOS,
    RevocacionPendiente,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.unit_of_work import (
    SQLAlchemyUnitOfWork,
)
from tests.unit.modules.user.apple_de_prueba import SERVICES_ID, AppleFalso, cifrado

pytestmark = pytest.mark.asyncio

AHORA = datetime(2026, 12, 3, 12)


@contextlib.asynccontextmanager
async def _sesion():
    override = fastapi_app.dependency_overrides[get_db_session]
    async with contextlib.aclosing(override()) as sesiones:
        async for sesion in sesiones:
            yield sesion
            return


async def _encola(
    token: str,
    *,
    fallos: int = 0,
    ultimo: datetime | None = None,
    creada: datetime | None = None,
):
    revocacion = RevocacionPendiente.encola(
        cifrado().cifra(token, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE),
        SERVICES_ID,
        ahora=creada or AHORA - timedelta(hours=1),
    )
    for _ in range(fallos):
        revocacion.anota_un_fallo(ultimo or AHORA - timedelta(days=1))
    async with _sesion() as sesion:
        uow = SQLAlchemyUnitOfWork(sesion)
        async with uow:
            await uow.apple_revocations.save(revocacion)
    return revocacion


async def _cola() -> list[RevocacionPendiente]:
    """Toda la cola, leída de la BD (la más antigua primero)."""
    from sqlalchemy import select

    async with _sesion() as sesion:
        resultado = await sesion.execute(
            select(RevocacionPendiente).order_by(RevocacionPendiente._created_at)
        )
        return list(resultado.scalars().all())


async def _una_vuelta(servicio: ReintentaLasRevocaciones):
    """Como la tarea: reclama (y confirma) y luego procesa."""
    return await servicio.procesa(await servicio.reclama())


async def test_a_round_revokes_due_rows_backs_off_failures_and_skips_the_rest(
    client: AsyncClient,
):
    """
    Given: Una nueva, una aún en su espera, una agotada y Apple que revoca
    When: Una vuelta del reintento
    Then: Solo la nueva se revoca y sale; las otras dos siguen como estaban
    """
    await _encola("nueva")
    esperando = await _encola("esperando", fallos=1, ultimo=AHORA - timedelta(seconds=10))
    agotada = await _encola("agotada", fallos=MAXIMO_DE_INTENTOS)
    apple = AppleFalso()

    async with _sesion() as sesion:
        await _una_vuelta(
            ReintentaLasRevocaciones(
                SQLAlchemyUnitOfWork(sesion), apple, cifrado(), reloj=lambda: AHORA
            )
        )

    assert apple.revocados == [("nueva", SERVICES_ID)]
    assert {r.id for r in await _cola()} == {esperando.id, agotada.id}


async def test_a_failing_round_stores_the_attempt_and_next_time(client: AsyncClient):
    """
    Given: Una revocación nueva y Apple que falla
    When: Una vuelta
    Then: En la BD: un intento, la hora del fallo y el siguiente a un minuto
    """
    await _encola("falla")

    async with _sesion() as sesion:
        await _una_vuelta(
            ReintentaLasRevocaciones(
                SQLAlchemyUnitOfWork(sesion),
                AppleFalso(falla_la_revocacion=True),
                cifrado(),
                reloj=lambda: AHORA,
            )
        )

    (fila,) = await _cola()
    assert (fila.attempts, fila.last_error_at) == (1, AHORA)
    assert fila.next_attempt_at == AHORA + timedelta(minutes=1)


async def test_find_vencidas_skips_rows_locked_by_another_round(client: AsyncClient):
    """
    Given: Una vuelta que tiene bloqueada la única revocación que toca
    When: Otra vuelta busca las que tocan, a la vez
    Then: No la ve (SKIP LOCKED): nunca se revoca dos veces a la vez
    """
    await _encola("una")
    override = fastapi_app.dependency_overrides[get_db_session]
    async with contextlib.aclosing(override()) as sesiones:
        async for primera in sesiones:
            motor = create_async_engine(primera.bind.url)
            try:
                uow1 = SQLAlchemyUnitOfWork(primera)
                async with uow1:
                    tomadas = await uow1.apple_revocations.find_vencidas(AHORA, 10)
                    async with AsyncSession(motor) as segunda:
                        otra = await SQLAlchemyUnitOfWork(segunda).apple_revocations.find_vencidas(
                            AHORA, 10
                        )
                        await segunda.rollback()
            finally:
                await motor.dispose()
            break

    assert len(tomadas) == 1
    assert otra == []


async def test_failures_are_counted_in_the_database_and_rows_leased(client: AsyncClient):
    """
    Given: Una revocación que toca y Apple que falla
    When: Una vuelta la reclama y, antes de procesarla, otra intenta reclamar
    Then: La segunda no ve nada (plazo de 5 min guardado); el fallo queda sumado en la BD
    """
    await _encola("falla")
    apple = AppleFalso(falla_la_revocacion=True)

    async with _sesion() as sesion:
        servicio = ReintentaLasRevocaciones(
            SQLAlchemyUnitOfWork(sesion), apple, cifrado(), reloj=lambda: AHORA
        )
        reclamadas = await servicio.reclama()
    async with _sesion() as otra:
        assert (
            await ReintentaLasRevocaciones(
                SQLAlchemyUnitOfWork(otra), apple, cifrado(), reloj=lambda: AHORA
            ).reclama()
            == []
        )
    async with _sesion() as sesion:
        await ReintentaLasRevocaciones(
            SQLAlchemyUnitOfWork(sesion), apple, cifrado(), reloj=lambda: AHORA
        ).procesa(reclamadas)

    (fila,) = await _cola()
    assert fila.attempts == 1
    assert fila.next_attempt_at == AHORA + timedelta(minutes=1)


async def test_immediate_attempt_and_a_retry_round_on_a_new_row_revoke_it_once(
    client: AsyncClient,
):
    """
    Given: Una revocación recién encolada (la de un desvincular, por ejemplo)
    When: A la vez, el intento inmediato y una vuelta del reintento
    Then: Sin esperas de bloqueo (< 5 s), una sola revocación en Apple y la fila fuera
    """
    import asyncio

    from src.modules.user.application.services.intenta_las_revocaciones import (
        IntentaLasRevocaciones,
    )
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    ahora = ahora_utc_sin_zona()
    nueva = await _encola("nueva", creada=ahora)
    apple = AppleFalso()

    async def _inmediato():
        async with _sesion() as sesion:
            return await IntentaLasRevocaciones(
                SQLAlchemyUnitOfWork(sesion), apple, cifrado()
            ).intenta([nueva])

    async def _reintento():
        async with _sesion() as sesion:
            return await _una_vuelta(
                ReintentaLasRevocaciones(
                    SQLAlchemyUnitOfWork(sesion), apple, cifrado(), reloj=lambda: ahora
                )
            )

    await asyncio.wait_for(asyncio.gather(_inmediato(), _reintento()), timeout=5)

    assert apple.revocados == [("nueva", SERVICES_ID)]
    assert await _cola() == []


async def test_sql_and_in_memory_queues_follow_the_same_rules(client: AsyncClient):
    """
    Given: Las mismas filas en la cola de la BD y en la de memoria (nueva en su espera,
           vencida, con fallos en espera y vencidos, agotada reciente y vieja)
    When: Se piden las que tocan, se apunta un fallo y se purgan las agotadas
    Then: Las dos dan lo mismo (la de memoria es la de los tests unitarios)
    """
    from src.modules.user.infrastructure.persistence.in_memory.in_memory_revocacion_pendiente_repository import (
        InMemoryRevocacionPendienteRepository,
    )

    casos = [
        {"token": "en-espera", "creada": AHORA - timedelta(minutes=1)},
        {"token": "vencida"},
        {"token": "fallo-en-espera", "fallos": 2, "ultimo": AHORA - timedelta(minutes=1)},
        {"token": "fallo-vencido", "fallos": 2, "ultimo": AHORA - timedelta(hours=1)},
        {
            "token": "agotada-reciente",
            "fallos": MAXIMO_DE_INTENTOS,
            "ultimo": AHORA - timedelta(days=1),
        },
        {
            "token": "agotada-vieja",
            "fallos": MAXIMO_DE_INTENTOS,
            "ultimo": AHORA - timedelta(days=40),
        },
    ]
    memoria = InMemoryRevocacionPendienteRepository()
    filas = []
    for caso in casos:
        fila = await _encola(**caso)
        filas.append(fila)
        gemela = RevocacionPendiente(
            id=fila.id,
            token_cifrado=fila.token_cifrado,
            client_id=fila.client_id,
            attempts=fila.attempts,
            last_error_at=fila.last_error_at,
            created_at=fila.created_at,
            next_attempt_at=fila.next_attempt_at,
        )
        await memoria.save(gemela)

    async with _sesion() as sesion:
        uow = SQLAlchemyUnitOfWork(sesion)
        async with uow:
            en_la_bd = {r.id for r in await uow.apple_revocations.find_vencidas(AHORA, 100)}
    assert en_la_bd == {r.id for r in await memoria.find_vencidas(AHORA, 100)}

    vencida = filas[1].id
    async with _sesion() as sesion:
        uow = SQLAlchemyUnitOfWork(sesion)
        async with uow:
            intentos_bd = await uow.apple_revocations.registra_un_fallo(vencida, AHORA)
    assert intentos_bd == await memoria.registra_un_fallo(vencida, AHORA)

    async with _sesion() as sesion:
        uow = SQLAlchemyUnitOfWork(sesion)
        async with uow:
            purgadas_bd = await uow.apple_revocations.purga_agotadas(AHORA - timedelta(days=30))
            agotadas_bd = await uow.apple_revocations.cuenta_agotadas()
    assert purgadas_bd == await memoria.purga_agotadas(AHORA - timedelta(days=30)) == 1
    assert agotadas_bd == await memoria.cuenta_agotadas() == 1
    assert {r.id for r in await _cola()} == {r.id for r in memoria.todas()}


async def test_concurrent_web_and_native_sign_ins_keep_both_tokens(client: AsyncClient):
    """
    Given: Una cuenta con su Apple vinculado, sin tokens
    When: A la vez, un acceso desde la web y otro desde la app de iOS (dos sesiones)
    Then: El vínculo guarda los dos, cada uno con su cliente: el segundo espera al bloqueo
          (cuenta y luego vínculo) y lee lo que el primero confirmó (CodeRabbit en #123)
    """
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    from src.modules.user.application.ports.cifrado_de_secretos_port import (
        CONTEXTO_REFRESH_TOKEN_DE_APPLE as CONTEXTO,
    )
    from src.modules.user.application.ports.identidad_externa import IdentidadExterna
    from src.modules.user.application.services.resuelve_la_cuenta_externa import (
        ResuelveLaCuentaExterna,
    )
    from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
    from src.modules.user.domain.value_objects.email import Email
    from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
    from tests.conftest import create_authenticated_user
    from tests.unit.modules.user.apple_de_prueba import BUNDLE_ID

    email = "concurrente@example.com"
    await create_authenticated_user(client, email, "V@l1dP@ss123!", "Ana", "Lopez")
    async with _sesion() as sesion:
        uow = SQLAlchemyUnitOfWork(sesion)
        async with uow:
            user = await uow.users.find_by_email(Email(email))
            await uow.oauth_accounts.save(
                UserOAuthAccount.create(user.id, OAuthProvider.APPLE, "apple-sub-c", email)
            )

    def _identidad(token: str, client_id: str) -> IdentidadExterna:
        return IdentidadExterna(
            provider=OAuthProvider.APPLE,
            subject="apple-sub-c",
            email=email,
            email_verified=True,
            first_name="",
            last_name="",
            is_private_email=False,
            refresh_token=token,
            client_id=client_id,
        )

    async def _entra(token: str, client_id: str):
        async with _sesion() as sesion:
            await ResuelveLaCuentaExterna(
                SQLAlchemyUnitOfWork(sesion),
                security_audit=MagicMock(),
                email_service=AsyncMock(),
                cifrado=cifrado(),
            ).resuelve(_identidad(token, client_id), ip_address="1.2.3.4", user_agent="UA")

    await asyncio.wait_for(
        asyncio.gather(_entra("rt-web", SERVICES_ID), _entra("rt-ios", BUNDLE_ID)), timeout=10
    )

    async with _sesion() as sesion:
        uow = SQLAlchemyUnitOfWork(sesion)
        async with uow:
            vinculo = await uow.oauth_accounts.find_by_provider_and_provider_user_id(
                OAuthProvider.APPLE, "apple-sub-c"
            )
    guardados = {
        cliente: cifrado().descifra(token, contexto=CONTEXTO)
        for token, cliente in vinculo.tokens_guardados()
    }
    assert guardados == {SERVICES_ID: "rt-web", BUNDLE_ID: "rt-ios"}
