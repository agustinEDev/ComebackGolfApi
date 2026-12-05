"""
Tests de la búsqueda por nombre en el repositorio en memoria.

El doble tiene que comportarse igual que el real en lo que a visibilidad se
refiere: si diverge, los tests que lo usan darían por buena una búsqueda que en
producción devuelve cuentas desactivadas.
"""

import pytest

from src.modules.user.domain.entities.user import User
from src.modules.user.infrastructure.persistence.in_memory.in_memory_user_repository import (
    InMemoryUserRepository,
)


def build_user(first_name: str, last_name: str, email: str) -> User:
    """Crea un usuario válido."""
    return User.create(
        first_name=first_name,
        last_name=last_name,
        email_str=email,
        plain_password="ValidPassword123!",
    )


@pytest.mark.asyncio
async def test_search_excludes_deactivated_accounts():
    """
    GIVEN: Una cuenta activa y otra desactivada con el mismo apellido
    WHEN: Se busca por ese apellido
    THEN: Solo aparece la activa
    """
    repository = InMemoryUserRepository()
    active = build_user("Alicia", "Buscable", "alicia@example.com")
    deactivated = build_user("Alberto", "Buscable", "alberto@example.com")
    deactivated.deactivate()
    await repository.save(active)
    await repository.save(deactivated)

    results = await repository.search_by_partial_name("Buscable")

    found_ids = {user.id for user in results}
    assert active.id in found_ids
    assert deactivated.id not in found_ids


@pytest.mark.asyncio
async def test_search_finds_a_reactivated_account():
    """
    GIVEN: Una cuenta desactivada y vuelta a activar
    WHEN: Se busca por su apellido
    THEN: Aparece, porque el filtro mira el estado actual
    """
    repository = InMemoryUserRepository()
    user = build_user("Regreso", "Reactivado", "regreso@example.com")
    user.deactivate()
    user.reactivate()
    await repository.save(user)

    results = await repository.search_by_partial_name("Reactivado")

    assert user.id in {found.id for found in results}


@pytest.mark.asyncio
async def test_the_limit_counts_only_visible_accounts():
    """
    GIVEN: Varias cuentas desactivadas y una activa que comparten apellido
    WHEN: Se busca con un límite de 2
    THEN: La activa sale igualmente

    Las desactivadas se descartan antes de contar; si consumieran cupo, una
    cuenta legítima podría quedar fuera de los resultados por culpa de cuentas
    que nadie debería ver.
    """
    repository = InMemoryUserRepository()
    for index in range(3):
        hidden = build_user(f"Oculto{index}", "Compartido", f"oculto{index}@example.com")
        hidden.deactivate()
        await repository.save(hidden)
    visible = build_user("Visible", "Compartido", "visible@example.com")
    await repository.save(visible)

    results = await repository.search_by_partial_name("Compartido", limit=2)

    assert visible.id in {found.id for found in results}


@pytest.mark.asyncio
async def test_search_finds_a_user_by_their_alias():
    """
    GIVEN: Una cuenta cuyo alias no se parece a su nombre
    WHEN: Se busca por el alias
    THEN: Aparece — sin esto, ponerse un apodo te haría invisible para quien
          solo te conoce por él
    """
    repository = InMemoryUserRepository()
    user = build_user("Agustin", "Estevez", "agustin@example.com")
    user.update_profile(alias="Chuchi")
    await repository.save(user)

    results = await repository.search_by_partial_name("Chuchi")

    assert [found.id for found in results] == [user.id]


@pytest.mark.asyncio
async def test_search_by_alias_matches_a_fragment_and_ignores_case():
    """
    GIVEN: Una cuenta con alias "Chuchi"
    WHEN: Se busca "chu"
    THEN: Aparece, igual que ocurre con el nombre
    """
    repository = InMemoryUserRepository()
    user = build_user("Agustin", "Estevez", "agustin2@example.com")
    user.update_profile(alias="Chuchi")
    await repository.save(user)

    results = await repository.search_by_partial_name("chu")

    assert [found.id for found in results] == [user.id]


@pytest.mark.asyncio
async def test_search_by_alias_still_excludes_deactivated_accounts():
    """
    GIVEN: Una cuenta desactivada cuyo alias casa con la búsqueda
    WHEN: Se busca por ese alias
    THEN: No aparece — el alias no es una puerta trasera a la regla de
          visibilidad que protege a quien pidió desactivarse
    """
    repository = InMemoryUserRepository()
    active = build_user("Alicia", "Activa", "alicia2@example.com")
    deactivated = build_user("Alberto", "Inactivo", "alberto2@example.com")
    deactivated.update_profile(alias="Escondido")
    deactivated.deactivate()
    await repository.save(active)
    await repository.save(deactivated)

    results = await repository.search_by_partial_name("Escondido")

    assert results == []


@pytest.mark.asyncio
async def test_search_still_finds_users_without_an_alias():
    """
    GIVEN: Una cuenta sin alias
    WHEN: Se busca por su apellido
    THEN: Sigue apareciendo — la rama nueva del OR no puede tapar a nadie
    """
    repository = InMemoryUserRepository()
    user = build_user("Ana", "Sinalias", "ana@example.com")
    await repository.save(user)

    results = await repository.search_by_partial_name("Sinalias")

    assert [found.id for found in results] == [user.id]


@pytest.mark.asyncio
async def test_search_with_the_searcher_excluded_fills_the_limit_with_others():
    """
    GIVEN: Tres cuentas con el mismo apellido, una de ellas la de quien busca
    WHEN: Busca ese apellido con un límite de 2, diciendo quién es
    THEN: Salen las otras dos: él no ocupa un hueco (FE #938, 26 oct 2026)
    """
    repository = InMemoryUserRepository()
    # Primero en el orden: si no se le dejara fuera, ocuparía un hueco
    yo = build_user("Aaron", "Repetido", "yo@example.com")
    otros = [build_user(n, "Repetido", f"{n.lower()}@example.com") for n in ("Ana", "Bea")]
    for user in (yo, *otros):
        await repository.save(user)

    results = await repository.search_by_partial_name("Repetido", limit=2, exclude_user_id=yo.id)

    assert {user.id for user in results} == {user.id for user in otros}


@pytest.mark.asyncio
async def test_search_without_an_excluded_user_returns_every_match():
    """
    GIVEN: Una cuenta que coincide con la búsqueda
    WHEN: Se busca sin decir a quién dejar fuera (uso interno)
    THEN: Sale también esa cuenta, como antes
    """
    repository = InMemoryUserRepository()
    yo = build_user("Yo", "Repetido", "yo@example.com")
    await repository.save(yo)

    results = await repository.search_by_partial_name("Repetido")

    assert [user.id for user in results] == [yo.id]


@pytest.mark.asyncio
async def test_search_with_many_matches_returns_them_by_surname_then_name():
    """
    GIVEN: Tres cuentas que coinciden, guardadas sin orden
    WHEN: Se busca
    THEN: Salen por apellido y luego nombre, siempre igual: con más de 10
          coincidencias, las 10 que salen no cambian de una petición a otra
    """
    repository = InMemoryUserRepository()
    for nombre, apellido in (("Bea", "Ortega"), ("Ana", "Ortiz"), ("Ana", "Ortega")):
        await repository.save(
            build_user(nombre, apellido, f"{nombre}.{apellido}@example.com".lower())
        )

    results = await repository.search_by_partial_name("Ort")

    assert [(u.last_name, u.first_name) for u in results] == [
        ("Ortega", "Ana"),
        ("Ortega", "Bea"),
        ("Ortiz", "Ana"),
    ]


@pytest.mark.asyncio
async def test_f7_el_nombre_completo_solo_encuentra_cuentas_activas():
    """
    GIVEN: Una cuenta desactivada y otra activa con el mismo nombre completo
    WHEN: Se busca por ese nombre
    THEN: Sale la activa: la desactivada se descarta en la propia búsqueda (F7)
    """
    repository = InMemoryUserRepository()
    baja = build_user("Pepe", "Gemelo", "pepe-baja@example.com")
    activa = build_user("Pepe", "Gemelo", "pepe@example.com")
    baja.deactivate()
    await repository.save(baja)
    await repository.save(activa)

    assert await repository.find_by_full_name("Pepe Gemelo") == activa
    baja_sola = InMemoryUserRepository()
    await baja_sola.save(baja)
    assert await baja_sola.find_by_full_name("Pepe Gemelo") is None


@pytest.mark.asyncio
async def test_f2_la_busqueda_deja_fuera_los_ids_que_se_le_piden():
    """
    GIVEN: Tres cuentas con el mismo apellido
    WHEN: Se busca dejando fuera a dos (quienes me bloquearon)
    THEN: Solo sale la tercera, como en el repositorio real
    """
    repository = InMemoryUserRepository()
    uno = build_user("Uno", "Fuera", "uno@example.com")
    dos = build_user("Dos", "Fuera", "dos@example.com")
    tres = build_user("Tres", "Fuera", "tres@example.com")
    for user in (uno, dos, tres):
        await repository.save(user)

    results = await repository.search_by_partial_name("Fuera", exclude_user_ids={uno.id, dos.id})

    assert [u.id for u in results] == [tres.id]


@pytest.mark.asyncio
async def test_find_by_emails_returns_only_the_accounts_of_those_emails():
    """
    GIVEN: Tres cuentas
    WHEN: Se buscan dos de sus correos y uno que no es de nadie, de una vez
    THEN: Salen esas dos
    """
    from src.modules.user.domain.value_objects.email import Email

    repository = InMemoryUserRepository()
    cuentas = [build_user("Ana", "Uno", f"lote-{i}@example.com") for i in range(3)]
    for cuenta in cuentas:
        await repository.save(cuenta)

    encontradas = await repository.find_by_emails(
        [Email("lote-0@example.com"), Email("lote-2@example.com"), Email("nadie@example.com")]
    )

    assert {c.id for c in encontradas} == {cuentas[0].id, cuentas[2].id}
