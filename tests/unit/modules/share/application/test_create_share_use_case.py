"""
Crear un compartido (ADR-068, bloque A de CASOS.md, PR API-1: clasificaciones).

| Caso | Situación                                              | Resultado                          |
|------|--------------------------------------------------------|------------------------------------|
| A5   | General de un torneo en juego                          | Enlace /c/, imágenes, texto        |
| A7   | La lectura dice que no la ve (o no existe)             | ShareTargetNotFoundError           |
| A9   | Sin empezar                                            | ShareNotAvailableError NOT_STARTED |
| A10  | Quien comparte no está en la tabla                     | Podio de 5, sin resaltar           |
| A11  | Franja: él 14.º de 32                                  | Filas 12.º a 16.º, la suya marcada |
| A14  | Enfrentamiento Ryder                                   | Sus jugadores en `player_ids`      |
| A25  | Idioma `EN`, `en-GB`; otro; sin él con cuenta en `en`  | en, en; el de la cuenta; es        |
| A26  | Zona válida; desconocida; ninguna                      | Esa; la de la cuenta; Madrid       |
| A27  | Dos veces lo mismo                                     | Dos enlaces distintos              |
| A28  | 200 en 24 h                                            | ShareLimitReachedError             |
| A36  | Cuenta que ya no está activa                           | AccountNoLongerActiveError         |
| A28  | La cuota del día                                       | Bloqueada por cuenta antes de contar|
| G3   | Las cuentas que salen, a la vez que su borrado         | Bloqueadas en orden; una ya borrada,|
|      |                                                        | «Jugador»                          |
| B1   | La instantánea                                         | Sin ids; quien comparte, momento   |
| B9   | Él sin puesto (sin empezar, NR)                        | Podio de 5                         |
| A13  | Tabla sin ninguna fila con puesto                      | ShareNotAvailableError NOT_STARTED |
| B18  | En juego, tras el 12 / terminado                       | `tras` 12 en cada fila / ninguno   |
| B21  | Título y nombres larguísimos                           | Cortados: nunca pasa del tope      |
| G2   | Las cuentas de una tabla                               | Alineadas con sus filas (None)     |
"""

import hashlib
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from src.modules.share.application.dto.share_dto import CreateShareRequestDTO
from src.modules.share.application.exceptions import (
    MotivoNoDisponible,
    ShareLimitReachedError,
    ShareNotAvailableError,
    ShareNotSupportedError,
    ShareTargetNotFoundError,
)
from src.modules.share.application.ports.lectura_port import (
    ClasificacionLeida,
    FilaLeida,
    ILectorDeLoCompartido,
    TablaLeida,
)
from src.modules.share.application.ports.servicios_port import IReferenciasDeLosCompartidos
from src.modules.share.application.use_cases.create_share_use_case import (
    COMPARTIDOS_AL_DIA,
    CreateShareUseCase,
)
from src.modules.share.domain.entities.share import Share
from src.modules.share.domain.value_objects.instantanea import (
    EstadisticasDelPerfil,
    EstadoDelJuego,
    HoyoDeLaTarjeta,
    MarcadorRyder,
    ModoDeLaTabla,
    PartidoRyder,
    TablaDeStrokePlay,
    TarjetaDelJugador,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.share.infrastructure.persistence.in_memory import InMemoryShareUnitOfWork
from src.modules.user.domain.errors.user_errors import AccountNoLongerActiveError
from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.asyncio

SITIO = "https://www.comebackgolf.com"


class _Referencias(IReferenciasDeLosCompartidos):
    """Referencias predecibles con la huella de verdad."""

    def __init__(self):
        self.dadas = 0

    def nueva(self) -> str:
        self.dadas += 1
        return f"{self.dadas:032d}"

    def huella(self, referencia: str) -> str | None:
        return hashlib.sha256(referencia.encode()).hexdigest() if len(referencia) == 32 else None


class _Lector(ILectorDeLoCompartido):
    def __init__(self, leida: ClasificacionLeida | None):
        self.leida = leida
        self.pedidas: list[tuple] = []
        self.tipos: list[tuple] = []

    async def lee(self, scope, target_id, quien, es_admin, *, kind=None, subject_id=None):
        self.pedidas.append((scope, target_id, quien, es_admin))
        self.tipos.append((kind, subject_id))
        if self.leida is None:
            raise ShareTargetNotFoundError("Not found")
        return self.leida


class _Usuarios(SimpleNamespace):
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None


def _tabla(filas: int, yo: UUID | None = None, mi_puesto: int | None = None) -> TablaLeida:
    """`filas` jugadores por puntos; si `yo`, en el puesto `mi_puesto` (None: sin puesto)."""
    leidas = []
    for i in range(filas):
        puesto = i + 1
        user = uuid4()
        if yo is not None and puesto == (mi_puesto or filas):
            user = yo
        leidas.append(
            FilaLeida(
                user_id=user,
                puesto=None if (user == yo and mi_puesto is None) else puesto,
                empatado=False,
                nombre=f"Jugador {puesto}",
                valor=50 - i,
                golpes_brutos=None,
                golpes_netos=None,
                tras=12,
            )
        )
    return TablaLeida(TipoDeTabla.STABLEFORD, tuple(leidas))


def _leida(contenido, estado=EstadoDelJuego.LIVE, player_ids=()) -> ClasificacionLeida:
    return ClasificacionLeida(
        titulo="Liga Invierno",
        subtitulo="Stableford",
        dia=date(2026, 12, 13),
        estado=estado,
        contenido=contenido,
        player_ids=tuple(player_ids),
    )


class _Escena:
    def __init__(self, leida: ClasificacionLeida | None, activa: bool = True):
        self.yo = UserId.generate()
        self.uow = InMemoryShareUnitOfWork()
        self.lector = _Lector(leida)
        self.referencias = _Referencias()
        self.bloqueadas: list[UserId] = []
        escena = self

        self.borradas: set[UserId] = set()
        self.privadas: set[UserId] = set()

        class _Repo:
            async def lock_active(self, user_id):
                escena.bloqueadas.append(user_id)
                return activa and user_id not in escena.borradas

            async def lock_for_pairing(self, user_ids):
                """Como el de verdad: en orden de id, y solo las activas."""
                ordenadas = sorted(user_ids, key=lambda u: str(u.value))
                escena.bloqueadas.extend(ordenadas)
                return {u for u in ordenadas if u not in escena.borradas}

            async def find_by_ids(self, user_ids):
                """Si comparte su actividad: no, las de `privadas`."""
                return [
                    SimpleNamespace(id=u, share_activity=u not in escena.privadas) for u in user_ids
                ]

        self.usuarios = _Usuarios(users=_Repo())

    def caso(self) -> CreateShareUseCase:
        return CreateShareUseCase(self.uow, self.usuarios, self.lector, self.referencias, SITIO)

    async def crear(self, scope=ShareScope.OVERALL, **kw):
        datos = {
            "user_id": self.yo.value,
            "is_admin": False,
            "sharer_name": "Agustín",
            "kind": ShareKind.STANDINGS,
            "scope": scope,
            "target_id": uuid4(),
            "theme": Theme.LIGHT,
            "language": None,
            "account_language": None,
            "time_zone": None,
            "account_time_zone": None,
        } | kw
        return await self.caso().execute(CreateShareRequestDTO(**datos))

    def guardados(self) -> list[Share]:
        return list(self.uow.shares._por_huella.values())


async def test_a5_create_overall_standings_returns_link_images_and_text():
    """
    Given: la general de una Ryder en juego
    When: el jugador la comparte
    Then: un enlace /c/ con su referencia, las dos imágenes, el texto, y un compartido guardado
    """
    escena = _Escena(_leida(MarcadorRyder("Norte", "Sur", 8.5, 5.5)))

    respuesta = await escena.crear()

    referencia = respuesta.url.removeprefix(f"{SITIO}/c/")
    assert len(referencia) == 32
    assert respuesta.image_paths == {
        "light": f"/api/v1/shares/{referencia}/image/v1/light.png",
        "dark": f"/api/v1/shares/{referencia}/image/v1/dark.png",
    }
    assert "Liga Invierno" in respuesta.text and respuesta.url in respuesta.text
    (guardado,) = escena.guardados()
    assert guardado.huella == hashlib.sha256(referencia.encode()).hexdigest()
    assert guardado.shared_by == escena.yo
    assert guardado.instantanea.contenido == MarcadorRyder("Norte", "Sur", 8.5, 5.5)
    assert escena.bloqueadas == [escena.yo]


async def test_a5_create_reads_through_the_owner_module_as_the_sharer():
    """
    Given: un admin que comparte
    When: se crea
    Then: la lectura recibe el alcance, el destino, quién mira y si es admin
    """
    escena = _Escena(_leida(MarcadorRyder("A", "B", 0, 0)))
    destino = uuid4()

    await escena.crear(target_id=destino, is_admin=True)

    assert escena.lector.pedidas == [(ShareScope.OVERALL, destino, escena.yo, True)]


async def test_a7_create_when_reader_cannot_see_it_raises_not_found():
    """
    Given: un destino que quien comparte no ve (o que no existe)
    When: lo comparte
    Then: ShareTargetNotFoundError y no se guarda nada
    """
    escena = _Escena(None)

    with pytest.raises(ShareTargetNotFoundError):
        await escena.crear()

    assert escena.guardados() == []


async def test_a9_create_not_started_raises_not_available():
    """
    Given: un torneo que no ha empezado (la lectura no trae estado)
    When: se comparte
    Then: ShareNotAvailableError con NOT_STARTED, sin guardar nada
    """
    escena = _Escena(_leida(MarcadorRyder("A", "B", 0, 0), estado=None))

    with pytest.raises(ShareNotAvailableError) as error:
        await escena.crear()

    assert error.value.reason is MotivoNoDisponible.NOT_STARTED
    assert escena.guardados() == []


async def test_a11_b5_create_round_standings_keeps_the_window_around_the_sharer():
    """
    Given: una franja de 32 en la que quien comparte va 14.º
    When: la comparte
    Then: guarda las filas 12.ª a 16.ª, la suya resaltada, con 32 jugadores y modo WINDOW
    """
    escena = _Escena(None)
    escena.lector.leida = _leida(_tabla(32, escena.yo.value, 14))

    await escena.crear(scope=ShareScope.ROUND)

    (guardado,) = escena.guardados()
    tabla = guardado.instantanea.contenido
    assert isinstance(tabla, TablaDeStrokePlay)
    assert (tabla.jugadores, tabla.modo) == (32, ModoDeLaTabla.WINDOW)
    assert [f.puesto for f in tabla.filas] == [12, 13, 14, 15, 16]
    assert [f.resaltada for f in tabla.filas] == [False, False, True, False, False]
    assert len(guardado.player_ids) == 5
    assert escena.yo in guardado.player_ids


@pytest.mark.parametrize("en_la_tabla", [False, True])
async def test_a10_b9_create_without_a_position_keeps_the_top_five(en_la_tabla):
    """
    Given: quien comparte no juega (A10), o juega sin puesto (B9)
    When: comparte la general de 8
    Then: el podio de cinco, sin resaltar a nadie
    """
    escena = _Escena(None)
    escena.lector.leida = _leida(_tabla(8, escena.yo.value if en_la_tabla else None, None))

    await escena.crear()

    tabla = escena.guardados()[0].instantanea.contenido
    assert tabla.modo is ModoDeLaTabla.TOP
    assert [f.puesto for f in tabla.filas] == [1, 2, 3, 4, 5]
    assert not any(f.resaltada for f in tabla.filas)


async def test_a14_create_ryder_match_keeps_its_players_ids():
    """
    Given: un enfrentamiento de la Ryder
    When: se comparte
    Then: guarda sus jugadores en `player_ids` (para anonimizarlos), no en la instantánea
    """
    jugadores = (uuid4(), uuid4())
    partido = PartidoRyder("SINGLES", "Norte", "Sur", ("Ana R.",), ("Luis P.",), "2&1", "A", None)
    escena = _Escena(_leida(partido, EstadoDelJuego.FINAL, jugadores))

    await escena.crear(scope=ShareScope.RYDER_MATCH)

    (guardado,) = escena.guardados()
    assert {p.value for p in guardado.player_ids} == set(jugadores)
    assert guardado.instantanea.estado is EstadoDelJuego.FINAL


@pytest.mark.parametrize(
    ("web", "cuenta", "esperado"),
    [
        ("EN", None, Language.EN),
        ("en-GB", "es", Language.EN),
        ("xx", "en", Language.EN),
        (None, "en", Language.EN),
        (None, None, Language.ES),
        ("fr", None, Language.ES),
    ],
)
async def test_a25_create_takes_the_web_language_then_the_account_one(web, cuenta, esperado):
    """
    Given: el idioma de la web y el de la cuenta
    When: se crea
    Then: el de la web si es uno de los dos; si no, el de la cuenta; si no, español
    """
    escena = _Escena(_leida(MarcadorRyder("A", "B", 0, 0)))

    await escena.crear(language=web, account_language=cuenta)

    assert escena.guardados()[0].idioma is esperado


@pytest.mark.parametrize(
    ("web", "cuenta", "esperada"),
    [
        ("America/Mexico_City", "Europe/Madrid", "America/Mexico_City"),
        ("Marte/Olympus", "Europe/London", "Europe/London"),
        ("europe/madrid", None, "Europe/Madrid"),
        (None, None, "Europe/Madrid"),
    ],
)
async def test_a26_create_takes_the_browser_zone_then_the_account_one(web, cuenta, esperada):
    """
    Given: la zona del navegador y la de la cuenta
    When: se crea
    Then: la del navegador si existe; si no, la de la cuenta; si no, Madrid
    """
    escena = _Escena(_leida(MarcadorRyder("A", "B", 0, 0)))

    await escena.crear(time_zone=web, account_time_zone=cuenta)

    assert escena.guardados()[0].zona == esperada


async def test_a27_create_twice_gives_two_different_links():
    """
    Given: la misma clasificación
    When: se comparte dos veces con el mismo tema
    Then: dos enlaces distintos y dos filas (no se puede devolver uno ya dado)
    """
    escena = _Escena(_leida(MarcadorRyder("A", "B", 0, 0)))

    primero = await escena.crear()
    segundo = await escena.crear()

    assert primero.url != segundo.url
    assert len(escena.guardados()) == 2


async def test_a28_create_over_the_daily_budget_raises_limit_reached():
    """
    Given: una cuenta que ya creó los que caben en 24 h
    When: crea otro
    Then: ShareLimitReachedError, sin guardar más
    """
    escena = _Escena(_leida(MarcadorRyder("A", "B", 0, 0)))
    for _ in range(COMPARTIDOS_AL_DIA):
        await escena.crear()

    with pytest.raises(ShareLimitReachedError):
        await escena.crear()

    assert len(escena.guardados()) == COMPARTIDOS_AL_DIA


async def test_a28_older_than_a_day_do_not_count():
    """
    Given: los que caben, pero creados hace más de 24 h
    When: crea otro
    Then: se crea
    """
    escena = _Escena(_leida(MarcadorRyder("A", "B", 0, 0)))
    for _ in range(COMPARTIDOS_AL_DIA):
        await escena.crear()
    for share in escena.guardados():
        share.created_at -= timedelta(hours=25)

    await escena.crear()

    assert len(escena.guardados()) == COMPARTIDOS_AL_DIA + 1


async def test_a36_create_with_an_inactive_account_raises():
    """
    Given: una cuenta que se acaba de borrar (anonimizar)
    When: intenta compartir
    Then: AccountNoLongerActiveError (el 401 de siempre) y nada guardado
    """
    escena = _Escena(_leida(MarcadorRyder("A", "B", 0, 0)), activa=False)

    with pytest.raises(AccountNoLongerActiveError):
        await escena.crear()

    assert escena.guardados() == []


async def test_b1_snapshot_keeps_the_sharer_the_moment_and_no_ids():
    """
    Given: una franja en juego
    When: se comparte
    Then: la instantánea guarda quién comparte, el momento, el título y el día; sus filas no
        llevan ids
    """
    escena = _Escena(None)
    escena.lector.leida = _leida(_tabla(3, escena.yo.value, 2))
    antes = ahora_utc_sin_zona()

    await escena.crear(scope=ShareScope.ROUND, sharer_name="Agustín")

    instantanea = escena.guardados()[0].instantanea
    assert instantanea.quien_comparte == "Agustín"
    assert (instantanea.titulo, instantanea.dia) == ("Liga Invierno", date(2026, 12, 13))
    assert antes <= instantanea.momento <= ahora_utc_sin_zona()
    assert instantanea.estado is EstadoDelJuego.LIVE
    assert not hasattr(instantanea.contenido.filas[0], "user_id")


async def test_a13_create_table_without_any_placed_row_is_not_started():
    """
    Given: una franja (o una general) donde nadie tiene puesto todavía
    When: se comparte
    Then: ShareNotAvailableError NOT_STARTED: no hay nada que enseñar
    """
    escena = _Escena(None)
    tabla = _tabla(3)
    sin_puesto = tuple(replace(f, puesto=None) for f in tabla.filas)
    escena.lector.leida = _leida(TablaLeida(tabla.tipo, sin_puesto))

    with pytest.raises(ShareNotAvailableError) as error:
        await escena.crear(scope=ShareScope.ROUND)

    assert error.value.reason is MotivoNoDisponible.NOT_STARTED


@pytest.mark.parametrize(
    ("estado", "leidos", "tras"),
    [
        (EstadoDelJuego.LIVE, 12, 12),
        (EstadoDelJuego.FINAL, 12, None),
        # Con la vuelta acabada no se dice «tras el 18»
        (EstadoDelJuego.LIVE, 18, None),
        (EstadoDelJuego.LIVE, 0, None),
    ],
)
async def test_b18_create_keeps_holes_played_only_while_live(estado, leidos, tras):
    """
    Given: una franja leída con 12 hoyos jugados por fila
    When: se comparte en juego o ya terminada
    Then: en juego cada fila guarda «tras 12»; terminada, nada
    """
    escena = _Escena(None)
    tabla = _tabla(3, escena.yo.value, 2)
    filas = tuple(replace(f, tras=leidos) for f in tabla.filas)
    escena.lector.leida = _leida(TablaLeida(tabla.tipo, filas), estado=estado)

    await escena.crear(scope=ShareScope.ROUND)

    assert {f.tras for f in escena.guardados()[0].instantanea.contenido.filas} == {tras}


async def test_b21_create_cuts_long_titles_and_names():
    """
    Given: un título de 300 caracteres y nombres de 200
    When: se comparte
    Then: se guardan cortados (100 el título, 60 cada nombre y quien comparte)
    """
    escena = _Escena(None)
    tabla = _tabla(3, escena.yo.value, 2)
    largos = tuple(replace(f, nombre="N" * 200) for f in tabla.filas)
    escena.lector.leida = replace(
        _leida(TablaLeida(tabla.tipo, largos)), titulo="T" * 300, subtitulo="S" * 300
    )

    await escena.crear(scope=ShareScope.ROUND, sharer_name="Q" * 100)

    instantanea = escena.guardados()[0].instantanea
    assert (len(instantanea.titulo), len(instantanea.subtitulo)) == (100, 60)
    assert {len(f.nombre) for f in instantanea.contenido.filas} == {60}
    assert len(instantanea.quien_comparte) == 60


async def test_g2_create_keeps_player_ids_aligned_with_the_rows():
    """
    Given: una franja de tres donde una fila no tiene cuenta (un visitante no las ve)
    When: se comparte
    Then: `player_ids` va en el orden de las filas, con None donde no hay cuenta
    """
    escena = _Escena(None)
    tabla = _tabla(3, escena.yo.value, 2)
    filas = (replace(tabla.filas[0], user_id=None), *tabla.filas[1:])
    escena.lector.leida = _leida(TablaLeida(tabla.tipo, filas))

    await escena.crear(scope=ShareScope.ROUND)

    guardado = escena.guardados()[0]
    assert guardado.player_ids[0] is None
    assert guardado.player_ids[1] == escena.yo
    assert len(guardado.player_ids) == 3


async def test_b21_create_when_the_snapshot_does_not_fit_raises_too_big():
    """
    Given: un repositorio que dice que la instantánea no cabe (la última red)
    When: se comparte
    Then: ShareTooBigError (un 422), nunca un 500, y nada guardado
    """
    from src.modules.share.application.exceptions import ShareTooBigError
    from src.modules.share.domain.value_objects.instantanea import InstantaneaInvalidaError

    escena = _Escena(_leida(MarcadorRyder("A", "B", 1, 0)))

    async def no_cabe(_share):
        raise InstantaneaInvalidaError("too big")

    escena.uow.shares.add = no_cabe

    with pytest.raises(ShareTooBigError):
        await escena.crear()

    assert escena.guardados() == []


async def test_a2_create_accepts_the_longest_display_name_and_cuts_it():
    """
    Given: un nombre visible de 101 caracteres (nombre y apellidos de 50 y un espacio)
    When: se comparte
    Then: el DTO lo acepta (es el contrato del nombre visible) y la instantánea lo corta a 60
    """
    escena = _Escena(_leida(MarcadorRyder("A", "B", 1, 0)))

    await escena.crear(sharer_name="N" * 50 + " " + "A" * 50)

    assert len(escena.guardados()[0].instantanea.quien_comparte) == 60


async def test_a28_create_locks_the_daily_quota_of_the_account_before_counting():
    """
    Given: una cuenta que comparte
    When: se crea
    Then: se bloquea su cuota (un cerrojo exclusivo por cuenta) antes de contar e insertar,
        así dos a la vez en el límite no pasan las dos
    """
    escena = _Escena(_leida(MarcadorRyder("A", "B", 1, 0)))

    await escena.crear()

    assert escena.uow.shares.cuotas_bloqueadas == [escena.yo]


async def test_g3_create_locks_the_players_in_order_and_names_a_deleted_one_jugador():
    """
    Given: una franja con cinco jugadores, y uno cuya cuenta se acaba de borrar
    When: se comparte
    Then: se bloquean quien comparte y, después, las cuentas que salen en orden estable (el
        de los ids, como el borrado); la borrada sale como «Jugador» y sin su cuenta
    """
    escena = _Escena(None)
    escena.lector.leida = _leida(_tabla(5, escena.yo.value, 3))
    otras = [f.user_id for f in escena.lector.leida.contenido.filas if f.user_id != escena.yo.value]
    borrada = UserId(otras[1])
    escena.borradas.add(borrada)

    await escena.crear(scope=ShareScope.ROUND)

    assert escena.bloqueadas[0] == escena.yo
    assert escena.bloqueadas[1:] == sorted((UserId(u) for u in otras), key=lambda u: str(u.value))
    guardado = escena.guardados()[0]
    nombres = dict(zip(guardado.player_ids, guardado.instantanea.contenido.filas, strict=True))
    assert borrada not in guardado.player_ids
    assert [f.nombre for f in guardado.instantanea.contenido.filas].count("Jugador") == 1
    assert nombres[escena.yo].nombre != "Jugador"


def _tarjeta(jugados: int) -> TarjetaDelJugador:
    hoyos = tuple(
        HoyoDeLaTarjeta(n, 4, 5 if n <= jugados else None, False, 1, 2 if n <= jugados else None)
        for n in range(1, 19)
    )
    return TarjetaDelJugador(("Luis P.",), 14, True, hoyos)


@pytest.mark.parametrize(
    ("kind", "scope", "target", "subject"),
    [
        (ShareKind.SCORECARD, ShareScope.QUICK_MATCH, uuid4(), None),
        (ShareKind.STATS, ShareScope.PROFILE, uuid4(), None),
        (ShareKind.STANDINGS, ShareScope.STROKE_GROUP, uuid4(), None),
    ],
)
async def test_a24_create_with_a_pair_that_does_not_go_together_is_not_supported(
    kind, scope, target, subject
):
    """
    Given: tipo y alcance que no van juntos, o sin lo que necesitan
    When: se comparte
    Then: ShareNotSupportedError (un 422) sin leer nada
    """
    escena = _Escena(_leida(MarcadorRyder("A", "B", 1, 0)))

    with pytest.raises(ShareNotSupportedError):
        await escena.crear(kind=kind, scope=scope, target_id=target, subject_id=subject)

    assert escena.lector.pedidas == []


async def test_a18_create_scorecard_keeps_its_player_and_reads_with_kind_and_subject():
    """
    Given: la tarjeta de un jugador de una partida rápida
    When: se comparte
    Then: se lee como tarjeta de ese jugador (de quién es no se guarda: basta su instantánea)
    """
    luis = uuid4()
    escena = _Escena(_leida(_tarjeta(18), estado=EstadoDelJuego.FINAL))

    await escena.crear(kind=ShareKind.SCORECARD, scope=ShareScope.QUICK_MATCH, subject_id=luis)

    assert escena.lector.tipos == [(ShareKind.SCORECARD, luis)]
    guardado = escena.guardados()[0]
    assert not hasattr(guardado, "subject_id")
    assert isinstance(guardado.instantanea.contenido, TarjetaDelJugador)


async def test_a21_create_scorecard_without_any_hole_is_no_scores():
    """
    Given: una tarjeta sin ningún hoyo jugado
    When: se comparte
    Then: ShareNotAvailableError NO_SCORES
    """
    escena = _Escena(_leida(_tarjeta(0)))

    with pytest.raises(ShareNotAvailableError) as error:
        await escena.crear(
            kind=ShareKind.SCORECARD, scope=ShareScope.QUICK_MATCH, subject_id=uuid4()
        )

    assert error.value.reason is MotivoNoDisponible.NO_SCORES


async def test_a22_a23_create_stats_reads_the_sharers_own_and_needs_rounds():
    """
    Given: estadísticas con 41 vueltas, y otras sin ninguna
    When: se comparten (sin destino)
    Then: se leen las de quien comparte (su cuenta como destino); sin vueltas, NO_SCORES
    """
    # Como las lee su lector: sin título
    escena = _Escena(replace(_leida(EstadisticasDelPerfil(14.2, -1.3, 76, 23, 41)), titulo=""))

    await escena.crear(kind=ShareKind.STATS, scope=ShareScope.PROFILE, target_id=None)

    assert escena.lector.pedidas[0][1] == escena.yo.value
    assert escena.guardados()[0].target_id == escena.yo.value
    # El título de unas estadísticas es quien comparte
    assert escena.guardados()[0].instantanea.titulo == "Agustín"
    escena.lector.leida = _leida(EstadisticasDelPerfil(None, None, None, 0, 0))
    with pytest.raises(ShareNotAvailableError) as error:
        await escena.crear(kind=ShareKind.STATS, scope=ShareScope.PROFILE, target_id=None)
    assert error.value.reason is MotivoNoDisponible.NO_SCORES


# ---- Revisión de API-2: privacidad, motivos, nombres del partido y día local ----


async def test_m2_player_not_sharing_activity_appears_as_jugador_without_hcp():
    """
    Given: una clasificación con un jugador que no comparte su actividad
    When: otro la comparte
    Then: ese sale como «Jugador», sin su HCP de juego y sin su cuenta; los demás, igual
    """
    escena = _Escena(None)
    tabla = _tabla(4, escena.yo.value, 2)
    tabla = TablaLeida(tabla.tipo, tuple(replace(f, hcp=10) for f in tabla.filas))
    escena.lector.leida = _leida(tabla)
    privada = next(UserId(f.user_id) for f in tabla.filas if f.user_id != escena.yo.value)
    escena.privadas.add(privada)

    await escena.crear(scope=ShareScope.ROUND)

    guardado = escena.guardados()[0]
    filas = guardado.instantanea.contenido.filas
    assert privada not in guardado.player_ids
    assert [(f.nombre, f.hcp) for f in filas].count(("Jugador", None)) == 1
    assert sum(1 for f in filas if f.hcp == 10) == 3


async def test_m2_only_the_player_shares_the_card_of_someone_not_sharing_activity():
    """
    Given: la tarjeta de Luis, que no comparte su actividad
    When: la comparte otro / la comparte él
    Then: a otro, ShareTargetNotFoundError (el 404 de no verla), sin guardar; a él, sí
    """
    luis = UserId.generate()
    escena = _Escena(_leida(_tarjeta(18), estado=EstadoDelJuego.FINAL, player_ids=[luis.value]))
    escena.privadas.add(luis)

    with pytest.raises(ShareTargetNotFoundError):
        await escena.crear(
            kind=ShareKind.SCORECARD, scope=ShareScope.QUICK_MATCH, subject_id=uuid4()
        )
    assert escena.guardados() == []

    escena.yo = luis
    await escena.crear(kind=ShareKind.SCORECARD, scope=ShareScope.QUICK_MATCH, subject_id=uuid4())
    assert escena.guardados()[0].instantanea.contenido.nombres == ("Luis P.",)


async def test_b11_not_started_comes_before_no_scores():
    """
    Given: algo sin empezar y sin golpes
    When: se comparte
    Then: NOT_STARTED (primero si ha empezado; luego si hay golpes)
    """
    escena = _Escena(_leida(_tarjeta(0), estado=None))

    with pytest.raises(ShareNotAvailableError) as error:
        await escena.crear(
            kind=ShareKind.SCORECARD, scope=ShareScope.QUICK_MATCH, subject_id=uuid4()
        )

    assert error.value.reason is MotivoNoDisponible.NOT_STARTED


async def test_b21_create_cuts_match_play_names():
    """
    Given: un match play con un nombre de 80 letras
    When: se comparte
    Then: el nombre se corta a 60 (como los de las tablas)
    """
    largo = "N" * 80
    partido = PartidoRyder("SINGLES", "", "", (largo,), ("Eva",), "3&2", "A", None)
    escena = _Escena(_leida(partido, estado=EstadoDelJuego.FINAL))

    await escena.crear(scope=ShareScope.QUICK_MATCH)

    assert escena.guardados()[0].instantanea.contenido.jugadores_a == ("N" * 60,)


async def test_b23_quick_match_day_is_the_local_one_of_the_sharer():
    """
    Given: una partida jugada el 20 dic a las 23:30 UTC, sin día puesto
    When: la comparte alguien en Madrid
    Then: el día es el 21 (el de Madrid)
    """
    leida = replace(
        _leida(_tarjeta(18), estado=EstadoDelJuego.FINAL),
        dia=None,
        jugada_en=datetime(2026, 12, 20, 23, 30),
    )
    escena = _Escena(leida)

    await escena.crear(
        kind=ShareKind.SCORECARD,
        scope=ShareScope.QUICK_MATCH,
        subject_id=uuid4(),
        time_zone="Europe/Madrid",
    )

    assert escena.guardados()[0].instantanea.dia == date(2026, 12, 21)


async def test_b24_quick_match_play_text_is_a_match_one():
    """
    Given: el match play de una partida rápida
    When: se comparte
    Then: el texto para enviar es el de un partido (por su contenido, no por su alcance)
    """
    partido = PartidoRyder("SINGLES", "", "", ("Ana",), ("Eva",), "3&2", "A", None)
    escena = _Escena(_leida(partido, estado=EstadoDelJuego.FINAL))
    ryder = _Escena(_leida(partido, estado=EstadoDelJuego.FINAL))

    rapida = await escena.crear(scope=ShareScope.QUICK_MATCH)
    de_la_ryder = await ryder.crear(scope=ShareScope.RYDER_MATCH)

    assert rapida.text.split("http")[0] == de_la_ryder.text.split("http")[0]


async def test_b25_final_table_with_nobody_ranked_can_be_shared_live_cannot():
    """
    Given: una tabla sin ningún puesto (uno solo que cuenta), terminada o en juego
    When: se comparte
    Then: terminada, 201; en juego, NOT_STARTED
    """
    sin_puestos = TablaLeida(
        TipoDeTabla.STABLEFORD,
        tuple(replace(f, puesto=None) for f in _tabla(3).filas),
    )
    final = _Escena(_leida(sin_puestos, estado=EstadoDelJuego.FINAL))
    en_juego = _Escena(_leida(sin_puestos, estado=EstadoDelJuego.LIVE))

    await final.crear(scope=ShareScope.QUICK_MATCH)
    with pytest.raises(ShareNotAvailableError) as error:
        await en_juego.crear(scope=ShareScope.ROUND)

    assert len(final.guardados()) == 1
    assert error.value.reason is MotivoNoDisponible.NOT_STARTED


async def test_g2_text_to_send_comes_from_the_anonymized_snapshot():
    """
    Given: un match play de una rápida cuyo rival acaba de borrar su cuenta
    When: se comparte
    Then: el texto para enviar sale de la instantánea guardada (anonimizada), no de lo leído
    """
    escena = _Escena(None)
    borrada = UserId.generate()
    partido = PartidoRyder("SINGLES", "", "", ("Agustín",), ("Rival Borrado",), "3&2", "A", None)
    escena.lector.leida = _leida(
        partido, estado=EstadoDelJuego.FINAL, player_ids=[escena.yo.value, borrada.value]
    )
    escena.borradas.add(borrada)
    usados = []
    import src.modules.share.application.use_cases.create_share_use_case as modulo

    original = modulo.para_enviar

    def espia(instantanea, *args):
        usados.append(instantanea)
        return original(instantanea, *args)

    modulo.para_enviar = espia
    try:
        await escena.crear(scope=ShareScope.QUICK_MATCH)
    finally:
        modulo.para_enviar = original

    assert usados[0].contenido.jugadores_b == ("Jugador",)
