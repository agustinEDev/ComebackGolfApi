"""
Las consultas y los borrados del borrado de una cuenta, en Postgres (2 dic 2026, ADR-059).

- `find_unfinished_run_by`: los torneos vivos que organiza, capitanea o subcapitanea.
- `find_unfinished_with_user`: las partidas rápidas sin terminar que creó o juega.
- Los borradores de datos personales de social y competición (el de usuarios lo recorre
  la prueba de la ruta).
"""

import json
from uuid import uuid4

import pytest
from sqlalchemy import text

from src.modules.competition.infrastructure.persistence.sqlalchemy.competition_repository import (
    SQLAlchemyCompetitionRepository,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.datos_personales_de_competicion import (
    SQLAlchemyDatosPersonalesDeCompeticion,
)
from src.modules.quick_match.infrastructure.persistence.sqlalchemy.quick_match_repository import (
    SQLAlchemyQuickMatchRepository,
)
from src.modules.social.infrastructure.persistence.sqlalchemy.datos_personales_sociales import (
    SQLAlchemyDatosPersonalesSociales,
)
from tests.integration.modules.competition.infrastructure.persistence.sqlalchemy.test_competition_find_by_id_for_update import (
    _competicion_con_campo,
)
from tests.integration.modules.competition.infrastructure.persistence.sqlalchemy.test_envelope_repository import (  # noqa: F401
    jugadores,
)
from tests.integration.modules.competition.infrastructure.persistence.sqlalchemy.test_match_repository_for_update import (  # noqa: F401
    creator_id,
    golf_course_id,
)
from tests.integration.modules.social.infrastructure.test_shared_games_repositories import (  # noqa: F401
    _rapida,
    campo,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def _en_estado(db_session, competicion, estado: str) -> None:
    await db_session.execute(
        text("UPDATE competitions SET status = :s WHERE id = :id"),
        {"s": estado, "id": str(competicion.id.value)},
    )
    await db_session.commit()


@pytest.mark.parametrize(("estado", "sale"), [("ACTIVE", True), ("COMPLETED", False)])
@pytest.mark.parametrize("columna", ["creator", "team_a_captain_id", "team_b_vice_captain_id"])
async def test_buscar_los_torneos_vivos_que_lleva_da_los_suyos_sin_terminar(
    db_session,
    creator_id,  # noqa: F811
    golf_course_id,  # noqa: F811
    jugadores,  # noqa: F811
    columna,
    estado,
    sale,
):
    """
    Given: Un torneo organizado por una cuenta, o con otra de capitana o subcapitana, en
           curso o terminado
    When: Se buscan los torneos vivos que lleva esa cuenta
    Then: Sale si sigue vivo; terminado, no
    """
    competicion = await _competicion_con_campo(db_session, creator_id, golf_course_id)
    quien = creator_id
    if columna != "creator":
        quien = jugadores[0]
        await db_session.execute(
            text(f"UPDATE competitions SET {columna} = :u WHERE id = :id"),
            {"u": str(quien.value), "id": str(competicion.id.value)},
        )
    await _en_estado(db_session, competicion, estado)

    lleva = await SQLAlchemyCompetitionRepository(db_session).find_unfinished_run_by(quien)

    assert [c.id for c in lleva] == ([competicion.id] if sale else [])


@pytest.mark.parametrize(("terminar", "sale"), [(False, True), (True, False)])
async def test_buscar_las_partidas_rapidas_sin_terminar_da_las_del_creador_y_los_jugadores(
    db_session,
    campo,  # noqa: F811
    jugadores,  # noqa: F811
    terminar,
    sale,
):
    """
    Given: Una partida rápida en juego o terminada, creada por uno y jugada por otro
    When: Se buscan las sin terminar de cada uno, y de un tercero que no juega
    Then: En juego sale para los dos; terminada, para ninguno; al tercero, nunca
    """
    creador, jugador, otro = jugadores[0], jugadores[1], jugadores[2]
    partida = await _rapida(db_session, campo, creador, [jugador], terminar=terminar)
    repo = SQLAlchemyQuickMatchRepository(db_session)

    for quien in (creador, jugador):
        encontradas = await repo.find_unfinished_with_user(quien)
        assert [p.id for p in encontradas] == ([partida.id] if sale else [])
    assert await repo.find_unfinished_with_user(otro) == []


async def test_borrar_lo_social_de_una_cuenta_quita_lo_suyo_y_deja_lo_de_otros(
    db_session,
    jugadores,  # noqa: F811
):
    """
    Given: Una cuenta con una amistad en cada sentido, una denuncia hecha y otra recibida,
           y otras dos cuentas con su amistad y su denuncia entre ellas
    When: Se borran sus datos sociales
    Then: Fuera lo suyo en los dos sentidos; lo de los otros, intacto
    """
    yo, uno, dos = jugadores[0], jugadores[1], jugadores[2]
    for a, b in ((yo, uno), (dos, yo), (uno, dos)):
        await db_session.execute(
            text(
                "INSERT INTO friendships (id, requester_id, addressee_id, status, "
                "created_at, updated_at) VALUES (:f, :a, :b, 'ACCEPTED', now(), now())"
            ),
            {"f": str(uuid4()), "a": str(a.value), "b": str(b.value)},
        )
        await db_session.execute(
            text(
                "INSERT INTO player_reports (id, reporter_id, reported_id, reason, created_at)"
                " VALUES (:r, :a, :b, 'OTHER', now())"
            ),
            {"r": str(uuid4()), "a": str(a.value), "b": str(b.value)},
        )
    await db_session.commit()

    borradas = await SQLAlchemyDatosPersonalesSociales(db_session).borra_los_de(yo)
    await db_session.commit()

    assert borradas["friendships"] == 2 and borradas["player_reports"] == 2
    # Lo que queda de cada tabla, por sus dos extremos: solo la pareja (uno, dos)
    for tabla, de, a in (
        ("friendships", "requester_id", "addressee_id"),
        ("player_reports", "reporter_id", "reported_id"),
    ):
        quedan = await db_session.execute(text(f"SELECT {de}, {a} FROM {tabla}"))
        assert [tuple(str(v).strip() for v in fila) for fila in quedan.all()] == [
            (str(uno.value), str(dos.value))
        ], tabla


async def test_borrar_lo_de_competicion_quita_sus_invitaciones_por_id_o_por_correo(
    db_session,
    creator_id,  # noqa: F811
    golf_course_id,  # noqa: F811
    jugadores,  # noqa: F811
):
    """
    Given: Una invitación a su id con una dirección que ya no es la suya (la de antes de
           cambiarla), otra sin id a su correo de ahora (en mayúsculas, de antes de tener
           cuenta) y otra a otra persona
    When: Se borran sus datos de competición
    Then: Fuera las dos suyas (una solo por el id, otra solo por el correo); la de la otra
          persona se queda
    """
    competicion = await _competicion_con_campo(db_session, creator_id, golf_course_id)
    yo = jugadores[0]
    correo = (
        await db_session.execute(
            text("SELECT email FROM users WHERE id = :id"), {"id": str(yo.value)}
        )
    ).scalar_one()
    for invitado_id, invitado_correo in (
        (str(yo.value), "su-correo-de-antes@example.com"),
        (None, correo.upper()),
        (str(jugadores[1].value), "otra@example.com"),
    ):
        await db_session.execute(
            text(
                "INSERT INTO invitations (id, competition_id, inviter_id, invitee_email, "
                "invitee_user_id, status, expires_at, created_at, updated_at, sent_by_email)"
                " VALUES (:i, :c, :o, :e, :u, 'PENDING', now() + interval '7 days', now(), "
                "now(), false)"
            ),
            {
                "i": str(uuid4()),
                "c": str(competicion.id.value),
                "o": str(creator_id.value),
                "e": invitado_correo,
                "u": invitado_id,
            },
        )
    await db_session.commit()

    borradas = await SQLAlchemyDatosPersonalesDeCompeticion(db_session).borra_los_de(yo)
    await db_session.commit()

    assert borradas == {"invitations": 2}
    quedan = await db_session.execute(text("SELECT invitee_email FROM invitations"))
    assert quedan.scalars().all() == ["otra@example.com"]


async def test_borrar_lo_social_renombra_al_jugador_en_los_avisos_del_organizador(
    db_session,
    jugadores,  # noqa: F811
):
    """
    Given: El aviso «Ana se ha apuntado» del organizador, con el id y el nombre de Ana en
           el payload, y otro aviso suyo de otra jugadora
    When: Se borran los datos sociales de Ana
    Then: El aviso del organizador se queda, con «Jugador eliminado» y el resto del payload
          igual; el de la otra jugadora no cambia
    """
    organizador, ana, eva = jugadores[0], jugadores[1], jugadores[2]
    for jugadora, nombre in ((ana, "Ana Ruiz"), (eva, "Eva Gil")):
        await db_session.execute(
            text(
                "INSERT INTO activity_events (id, user_id, type, occurred_at, payload, "
                "source_match_id) VALUES (:i, :u, 'PLAYER_JOINED', now(), "
                "CAST(:p AS JSONB), :s)"
            ),
            {
                "i": str(uuid4()),
                "u": str(organizador.value),
                "p": json.dumps(
                    {"player_id": str(jugadora.value), "player_name": nombre, "waiting": False}
                ),
                "s": str(uuid4()),
            },
        )
    await db_session.commit()

    borradas = await SQLAlchemyDatosPersonalesSociales(db_session).borra_los_de(ana)
    await db_session.commit()

    assert borradas["activity_events_renamed"] == 1
    filas = await db_session.execute(
        text("SELECT payload FROM activity_events WHERE user_id = :u"),
        {"u": str(organizador.value)},
    )
    payloads = {p["player_id"]: p for p in filas.scalars().all()}
    assert payloads[str(ana.value)] == {
        "player_id": str(ana.value),
        "player_name": "Jugador eliminado",
        "waiting": False,
    }
    assert payloads[str(eva.value)]["player_name"] == "Eva Gil"


async def test_borrar_lo_social_quita_sus_avisos_de_que_pide_entrar(
    db_session,
    jugadores,  # noqa: F811
):
    """
    Given: El aviso «Ana pide entrar» del organizador y el de otra jugadora
    When: Se borran los datos sociales de Ana (su solicitud ya se retiró)
    Then: El de Ana se borra y se cuenta (auditoría); el de la otra se queda
    """
    organizador, ana, eva = jugadores[0], jugadores[1], jugadores[2]
    for jugadora in (ana, eva):
        await db_session.execute(
            text(
                "INSERT INTO activity_events (id, user_id, type, occurred_at, payload, "
                "source_match_id) VALUES (:i, :u, 'INVITE_LINK_ENTRY_REQUESTED', now(), "
                "CAST(:p AS JSONB), :s)"
            ),
            {
                "i": str(uuid4()),
                "u": str(organizador.value),
                "p": json.dumps({"player_id": str(jugadora.value), "player_name": "X"}),
                "s": str(uuid4()),
            },
        )
    await db_session.commit()

    borradas = await SQLAlchemyDatosPersonalesSociales(db_session).borra_los_de(ana)
    await db_session.commit()

    assert borradas["entry_requested_notices"] == 1
    quedan = await db_session.execute(
        text("SELECT payload ->> 'player_id' FROM activity_events WHERE user_id = :u"),
        {"u": str(organizador.value)},
    )
    assert quedan.scalars().all() == [str(eva.value)]
