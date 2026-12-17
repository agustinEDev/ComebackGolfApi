"""
Las referencias de los enlaces y la instantánea guardada en JSON (ADR-068).

| Caso | Situación                                         | Resultado                            |
|------|---------------------------------------------------|--------------------------------------|
| A5   | Referencia nueva                                  | 32 caracteres base64url, distintas   |
| A5   | Su huella                                         | El SHA-256 en hexadecimal            |
| C6   | Referencia de otro largo o con otros caracteres   | Sin huella (None)                    |
| B1   | Cada contenido, guardado y leído                  | Igual que antes                      |
| B21  | Con nombres de 60 caracteres                      | Por debajo de 8 KB                   |
| B1   | Una versión desconocida                           | ValueError                           |
"""

import hashlib
import json
from datetime import date, datetime

import pytest

from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    FilaDeLaTabla,
    Instantanea,
    MarcadorRyder,
    ModoDeLaTabla,
    PartidoRyder,
    TablaDeStrokePlay,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
from src.modules.share.infrastructure.adapters.referencias_de_los_compartidos import (
    ReferenciasDeLosCompartidos,
)
from src.modules.share.infrastructure.persistence.instantanea_en_json import (
    TAMANO_MAXIMO,
    de_json,
    en_json,
)


def test_a5_new_reference_is_32_url_safe_chars_and_unique():
    """
    Given: el generador
    When: se piden muchas
    Then: todas de 32 caracteres base64url y distintas
    """
    referencias = ReferenciasDeLosCompartidos()

    dadas = {referencias.nueva() for _ in range(200)}

    assert len(dadas) == 200
    assert all(len(r) == 32 and set(r) <= set(_BASE64URL) for r in dadas)


def test_a5_fingerprint_is_the_hex_sha256():
    """
    Given: una referencia
    When: se pide su huella
    Then: el SHA-256 de su texto, en hexadecimal minúsculo
    """
    referencias = ReferenciasDeLosCompartidos()
    referencia = referencias.nueva()

    assert referencias.huella(referencia) == hashlib.sha256(referencia.encode()).hexdigest()


@pytest.mark.parametrize(
    "referencia",
    ["", "a" * 31, "a" * 33, "a" * 31 + ".", "a" * 31 + "/", "á" * 32, "a" * 22 + "." + "a" * 22],
)
def test_c6_malformed_reference_has_no_fingerprint(referencia):
    """
    Given: algo que no tiene la forma de una referencia (un token de /i/ tampoco)
    When: se pide su huella
    Then: None, y quien llama contesta 404 sin tocar la base
    """
    assert ReferenciasDeLosCompartidos().huella(referencia) is None


_BASE64URL = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def _instantanea(contenido) -> Instantanea:
    return Instantanea(
        titulo="Copa de Invierno",
        subtitulo=None,
        dia=date(2026, 12, 13),
        estado=EstadoDelJuego.LIVE,
        momento=datetime(2026, 12, 13, 12, 40, 5),
        quien_comparte="Agustín",
        contenido=contenido,
    )


_FILA = FilaDeLaTabla(14, True, "Agustín E.", 34, 87, 73, True)
from src.modules.share.domain.value_objects.instantanea import (
    EstadisticasDelPerfil,
    HoyoDeLaTarjeta,
    TarjetaDelJugador,
)

_HOYOS = tuple(
    HoyoDeLaTarjeta(n, 4, None if n == 3 else 5, n == 3, 1, 0 if n == 3 else 2)
    for n in range(1, 19)
)
CONTENIDOS = [
    MarcadorRyder("Norte", "Sur", 8.5, 5.5),
    PartidoRyder("FOURBALL", "Norte", "Sur", ("A", "B"), ("C", "D"), "2&1", "A", None),
    PartidoRyder("SINGLES", "Norte", "Sur", ("A",), ("C",), "3UP", "B", 12),
    TablaDeStrokePlay(TipoDeTabla.MEDAL, 32, ModoDeLaTabla.WINDOW, (_FILA,) * 5),
    TablaDeStrokePlay(
        TipoDeTabla.STABLEFORD,
        2,
        ModoDeLaTabla.TOP,
        (FilaDeLaTabla(None, False, "X", None, None, None, False),),
    ),
    TablaDeStrokePlay(
        TipoDeTabla.MEDAL,
        4,
        ModoDeLaTabla.WINDOW,
        (FilaDeLaTabla(1, False, "Ana", -2, 80, 70, True, None, 12),),
    ),
    TarjetaDelJugador(("Ana",), True, _HOYOS),
    TarjetaDelJugador(("Ana", "Luis"), False, _HOYOS),
    EstadisticasDelPerfil(14.2, -1.3, 76, 23, 41),
    EstadisticasDelPerfil(None, None, None, 0, 0),
]


@pytest.mark.parametrize("contenido", CONTENIDOS)
def test_b1_snapshot_round_trips_through_json(contenido):
    """
    Given: cada clase de contenido
    When: se guarda en JSON y se vuelve a leer
    Then: es la misma instantánea
    """
    instantanea = _instantanea(contenido)

    assert de_json(en_json(instantanea)) == instantanea


def test_b21_snapshot_with_long_names_fits_in_8_kb():
    """
    Given: cinco filas con nombres de 60 caracteres y un título largo
    When: se guarda
    Then: cabe de sobra en el tope
    """
    fila = FilaDeLaTabla(100, True, "N" * 60, 999, 999, 999, False)
    tabla = TablaDeStrokePlay(TipoDeTabla.MEDAL, 999, ModoDeLaTabla.WINDOW, (fila,) * 5)
    instantanea = Instantanea(
        "T" * 100,
        "S" * 100,
        date(2026, 1, 1),
        EstadoDelJuego.FINAL,
        datetime(2026, 1, 1),
        "Q" * 60,
        tabla,
    )

    datos = en_json(instantanea)

    assert len(json.dumps(datos).encode()) < TAMANO_MAXIMO == 8 * 1024


def test_b1_unknown_snapshot_version_raises():
    """
    Given: un JSON de una versión que este código no conoce
    When: se lee
    Then: ValueError
    """
    datos = en_json(_instantanea(CONTENIDOS[0])) | {"version": 99}

    with pytest.raises(ValueError):
        de_json(datos)


def test_b1_snapshot_too_big_raises_on_save():
    """
    Given: una instantánea que pasaría del tope (no ocurre con los límites de los nombres)
    When: se guarda
    Then: ValueError, nunca una fila enorme
    """
    tabla = TablaDeStrokePlay(
        TipoDeTabla.MEDAL,
        1,
        ModoDeLaTabla.TOP,
        (FilaDeLaTabla(1, False, "N" * 9000, 1, 1, 1, False),),
    )

    with pytest.raises(ValueError):
        en_json(_instantanea(tabla))


async def test_b21_repository_rejects_a_snapshot_that_does_not_fit_before_saving():
    """
    Given: un compartido con una instantánea de más de 8 KB
    When: se da de alta en el repositorio
    Then: InstantaneaInvalidaError al momento (el caso de uso lo traduce a un 422)
    """
    from datetime import datetime as dt
    from uuid import uuid4

    from src.modules.share.domain.entities.share import Share
    from src.modules.share.domain.value_objects.instantanea import InstantaneaInvalidaError
    from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
    from src.modules.share.infrastructure.persistence.in_memory import InMemoryShareRepository
    from src.modules.user.domain.value_objects.language import Language
    from src.modules.user.domain.value_objects.user_id import UserId

    tabla = TablaDeStrokePlay(
        TipoDeTabla.MEDAL,
        1,
        ModoDeLaTabla.TOP,
        (FilaDeLaTabla(1, False, "N" * 9000, 1, 1, 1, False),),
    )
    share = Share.crear(
        huella="a" * 64,
        kind=ShareKind.STANDINGS,
        scope=ShareScope.OVERALL,
        target_id=uuid4(),
        shared_by=UserId.generate(),
        theme=Theme.LIGHT,
        idioma=Language.ES,
        zona="Europe/Madrid",
        instantanea=_instantanea(tabla),
        player_ids=(),
        ahora=dt(2026, 12, 16),
    )

    with pytest.raises(InstantaneaInvalidaError):
        await InMemoryShareRepository().add(share)


def test_c3_unreadable_snapshot_reads_as_empty():
    """
    Given: una fila con una instantánea de una versión que este código no conoce
    When: se lee con el tipo de la columna
    Then: None (lo compartido sale como borrado: página genérica), nunca un 500
    """
    from src.modules.share.infrastructure.persistence.sqlalchemy.share_mapper import (
        InstantaneaType,
    )

    datos = en_json(_instantanea(CONTENIDOS[0])) | {"version": 99}

    assert InstantaneaType().process_result_value(datos, None) is None


def test_b18_holes_played_survive_the_round_trip_and_old_rows_default_to_none():
    """
    Given: una fila en juego «tras el 12», y un JSON de antes sin el campo `tras`
    When: se guarda y se lee, y se lee el viejo
    Then: la primera conserva el 12; la vieja sale con `tras` None
    """
    fila = FilaDeLaTabla(3, False, "Ana", 36, 80, 72, True, 12)
    instantanea = _instantanea(
        TablaDeStrokePlay(TipoDeTabla.STABLEFORD, 9, ModoDeLaTabla.WINDOW, (fila,))
    )
    datos = en_json(instantanea)

    assert de_json(datos) == instantanea
    sin_tras = {k: v for k, v in datos["contenido"]["filas"][0].items() if k != "tras"}
    viejo = datos | {"contenido": datos["contenido"] | {"filas": [sin_tras]}}
    assert de_json(viejo).contenido.filas[0].tras is None


def test_c3_empty_snapshot_is_sql_null_not_json_null():
    """
    Given: la columna de la instantánea
    Then: un None se guarda como NULL de SQL (la CHECK de la tabla lo exige al vaciarla),
        no como el `null` de JSON
    """
    from src.modules.share.infrastructure.persistence.sqlalchemy.share_mapper import (
        InstantaneaType,
    )

    assert InstantaneaType().impl.none_as_null is True


async def test_g3_in_memory_rollback_restores_the_state_of_existing_shares():
    """
    Given: un compartido guardado en la unidad de trabajo en memoria
    When: dentro de un `async with` se vacía, se crea otro y algo falla
    Then: como en la base, el primero vuelve a tener su instantánea (el mismo objeto) y el
        nuevo no está
    """
    from datetime import datetime as dt
    from uuid import uuid4

    from src.modules.share.domain.entities.share import Share
    from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
    from src.modules.share.infrastructure.persistence.in_memory import InMemoryShareUnitOfWork
    from src.modules.user.domain.value_objects.language import Language
    from src.modules.user.domain.value_objects.user_id import UserId

    def nuevo(huella: str) -> Share:
        return Share.crear(
            huella=huella,
            kind=ShareKind.STANDINGS,
            scope=ShareScope.OVERALL,
            target_id=uuid4(),
            shared_by=UserId.generate(),
            theme=Theme.LIGHT,
            idioma=Language.ES,
            zona="Europe/Madrid",
            instantanea=_instantanea(CONTENIDOS[0]),
            player_ids=(),
            ahora=dt(2026, 12, 16),
        )

    uow = InMemoryShareUnitOfWork()
    primero = nuevo("a" * 64)
    async with uow:
        await uow.shares.add(primero)

    with pytest.raises(RuntimeError):
        async with uow:
            primero.marcar_sin_destino(dt(2026, 12, 17))
            await uow.shares.update(primero)
            await uow.shares.add(nuevo("b" * 64))
            raise RuntimeError("falla")

    assert await uow.shares.find_by_huella("b" * 64) is None
    leido = await uow.shares.find_by_huella("a" * 64)
    assert leido is primero
    assert primero.instantanea == _instantanea(CONTENIDOS[0]) and primero.gone_at is None


@pytest.mark.parametrize(
    ("clase", "guardado", "leido"),
    [
        (ShareKind, "SCORECARD", ShareKind.SCORECARD),
        (ShareKind, "PHOTO", None),
        (ShareScope, "PROFILE", ShareScope.PROFILE),
        (ShareScope, "TEAM", None),
        (ShareKind, None, None),
    ],
)
def test_m3_unknown_kind_or_scope_reads_as_none(clase, guardado, leido):
    """
    Given: una fila con un tipo o un alcance que esta versión no conoce (o conocido)
    When: se lee con el tipo de la columna
    Then: el valor conocido, o None sin error (lo compartido sale sin destino)
    """
    from src.modules.share.infrastructure.persistence.sqlalchemy.share_mapper import (
        EnumTolerante,
    )

    tipo = EnumTolerante(clase, 20)

    assert tipo.process_result_value(guardado, None) == leido
    assert tipo.process_bind_param(leido, None) == (None if leido is None else guardado)


def test_read_old_card_snapshot_with_playing_handicap_ignores_it():
    """
    Given: una tarjeta guardada antes de dejar de guardar el HCP de juego (`hcp_de_juego`)
    When: se lee, y se guarda una nueva
    Then: la vieja se lee igual, sin él; la nueva ya no lo lleva
    """
    instantanea = _instantanea(TarjetaDelJugador(("Ana",), True, _HOYOS))
    datos = en_json(instantanea)
    vieja = datos | {"contenido": datos["contenido"] | {"hcp_de_juego": 14}}

    assert de_json(vieja) == instantanea
    assert "hcp_de_juego" not in datos["contenido"]
