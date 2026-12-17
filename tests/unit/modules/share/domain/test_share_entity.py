"""
Un compartido (ADR-068): una instantánea inmutable con su huella, su tema y su idioma.

| Caso | Situación                                        | Resultado                           |
|------|--------------------------------------------------|-------------------------------------|
| S1   | Se crea                                          | Con su huella, su instantánea, vivo |
| S2   | Una huella que no son 64 hex                     | InvalidShareError                   |
| C3   | El destino ya no existe                          | Sin instantánea ni jugadores, fecha |
| C3   | Se marca dos veces                               | Se queda con la primera fecha       |
| S3   | Un id que no es un UUID                          | InvalidShareIdError                 |
| A24  | Tema, tipo o alcance desconocido                 | ValueError                          |
"""

from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from src.modules.share.domain.entities.share import InvalidShareError, Share
from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    Instantanea,
    MarcadorRyder,
)
from src.modules.share.domain.value_objects.share_id import InvalidShareIdError, ShareId
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.user_id import UserId

AHORA = datetime(2026, 12, 16, 12, 40)
HUELLA = "a" * 64


def _instantanea() -> Instantanea:
    return Instantanea(
        titulo="Copa de Invierno",
        subtitulo="Ryder Cup",
        dia=date(2026, 12, 13),
        estado=EstadoDelJuego.LIVE,
        momento=AHORA,
        quien_comparte="Agustín",
        contenido=MarcadorRyder("Norte", "Sur", 8.5, 5.5),
    )


def _compartido(huella: str = HUELLA) -> Share:
    return Share.crear(
        huella=huella,
        kind=ShareKind.STANDINGS,
        scope=ShareScope.OVERALL,
        target_id=uuid4(),
        shared_by=UserId.generate(),
        theme=Theme.DARK,
        idioma=Language.ES,
        zona="Europe/Madrid",
        instantanea=_instantanea(),
        player_ids=(UserId.generate(),),
        ahora=AHORA,
    )


def test_s1_create_share_keeps_its_snapshot_and_is_alive():
    """
    Given: una clasificación leída
    When: se crea el compartido
    Then: guarda la huella, el tema, el idioma, la instantánea y la fecha, y tiene destino
    """
    compartido = _compartido()

    assert compartido.huella == HUELLA
    assert compartido.theme is Theme.DARK
    assert compartido.idioma is Language.ES
    assert compartido.instantanea == _instantanea()
    assert compartido.created_at == AHORA
    assert len(compartido.player_ids) == 1
    assert not compartido.sin_destino
    assert compartido.gone_at is None


@pytest.mark.parametrize("huella", ["", "a" * 63, "a" * 65, "g" * 64, "A" * 64])
def test_s2_create_with_bad_fingerprint_raises(huella):
    """
    Given: una huella que no es un SHA-256 en hexadecimal minúsculo
    When: se crea
    Then: InvalidShareError (nunca se guarda un token en claro por error)
    """
    with pytest.raises(InvalidShareError):
        _compartido(huella)


def test_c3_mark_target_gone_empties_the_snapshot():
    """
    Given: un compartido cuyo destino se ha borrado
    When: se marca sin destino
    Then: ya no guarda la instantánea ni los jugadores, y sí cuándo se vio
    """
    compartido = _compartido()

    compartido.marcar_sin_destino(AHORA + timedelta(days=1))

    assert compartido.sin_destino
    assert compartido.instantanea is None
    assert compartido.player_ids == ()
    assert compartido.gone_at == AHORA + timedelta(days=1)


def test_c3_mark_target_gone_twice_keeps_the_first_date():
    """
    Given: un compartido ya sin destino
    When: se marca otra vez
    Then: se queda con la primera fecha
    """
    compartido = _compartido()
    compartido.marcar_sin_destino(AHORA + timedelta(days=1))

    compartido.marcar_sin_destino(AHORA + timedelta(days=2))

    assert compartido.gone_at == AHORA + timedelta(days=1)


def test_s3_share_id_rejects_what_is_not_a_uuid():
    """
    Given: un texto que no es un UUID
    When: se construye un ShareId
    Then: InvalidShareIdError; uno generado vale
    """
    with pytest.raises(InvalidShareIdError):
        ShareId("no-es-un-uuid")
    assert ShareId(str(ShareId.generate().value))


@pytest.mark.parametrize(
    ("enum", "valor"),
    [(Theme, "sepia"), (ShareKind, "PHOTO"), (ShareScope, "GALAXY")],
)
def test_a24_unknown_theme_kind_or_scope_raises(enum, valor):
    """
    Given: un tema, tipo o alcance que no existe
    When: se lee
    Then: ValueError
    """
    with pytest.raises(ValueError):
        enum(valor)


def test_a24_theme_values_are_the_ones_of_the_image_url():
    """
    Given: los dos temas
    Then: sus valores son los de la URL de la imagen (`light.png`, `dark.png`)
    """
    assert [t.value for t in Theme] == ["light", "dark"]


def _con_tabla(cuentas: tuple) -> Share:
    """Un compartido de una franja con tres filas; `cuentas`, alineadas con ellas."""
    from src.modules.share.domain.value_objects.instantanea import (
        FilaDeLaTabla,
        ModoDeLaTabla,
        TablaDeStrokePlay,
        TipoDeTabla,
    )

    filas = tuple(
        FilaDeLaTabla(i + 1, False, nombre, 40 - i, None, None, i == 1, None)
        for i, nombre in enumerate(("Ana G.", "Luis P.", "Eva R."))
    )
    instantanea = _instantanea()
    from dataclasses import replace

    return Share.crear(
        huella=HUELLA,
        kind=ShareKind.STANDINGS,
        scope=ShareScope.ROUND,
        target_id=uuid4(),
        shared_by=UserId.generate(),
        theme=Theme.LIGHT,
        idioma=Language.ES,
        zona="Europe/Madrid",
        instantanea=replace(
            instantanea,
            contenido=TablaDeStrokePlay(TipoDeTabla.STABLEFORD, 3, ModoDeLaTabla.WINDOW, filas),
        ),
        player_ids=cuentas,
        ahora=AHORA,
    )


def test_g2_anonymize_table_replaces_only_that_players_name():
    """
    Given: una franja con tres filas y sus cuentas alineadas
    When: la del medio borra su cuenta
    Then: su fila pasa a «Jugador» y su cuenta sale de `player_ids`; las demás, igual
    """
    ana, luis, eva = UserId.generate(), UserId.generate(), UserId.generate()
    compartido = _con_tabla((ana, luis, eva))

    compartido.anonimiza(luis, "Jugador")

    filas = compartido.instantanea.contenido.filas
    assert [f.nombre for f in filas] == ["Ana G.", "Jugador", "Eva R."]
    assert filas[1].resaltada and filas[1].valor == 39
    assert compartido.player_ids == (ana, None, eva)


def test_g2_anonymize_ryder_match_replaces_its_side():
    """
    Given: un fourball compartido (A: Ana y Luis; B: Eva y Pau)
    When: Eva borra su cuenta
    Then: en el lado B sale «Jugador» en su sitio; el resto, igual
    """
    from dataclasses import replace

    from src.modules.share.domain.value_objects.instantanea import PartidoRyder

    ana, luis, eva, pau = (UserId.generate() for _ in range(4))
    partido = PartidoRyder("FOURBALL", "N", "S", ("Ana", "Luis"), ("Eva", "Pau"), "2&1", "A", None)
    compartido = _compartido()
    compartido.instantanea = replace(compartido.instantanea, contenido=partido)
    compartido.player_ids = (ana, luis, eva, pau)

    compartido.anonimiza(eva, "Jugador")

    contenido = compartido.instantanea.contenido
    assert contenido.jugadores_a == ("Ana", "Luis")
    assert contenido.jugadores_b == ("Jugador", "Pau")
    assert compartido.player_ids == (ana, luis, None, pau)


def test_g2_anonymize_someone_who_is_not_there_changes_nothing():
    """
    Given: una franja donde no sale esa cuenta (o un compartido ya vacío)
    When: se anonimiza
    Then: nada cambia
    """
    cuentas = (UserId.generate(), UserId.generate(), UserId.generate())
    compartido = _con_tabla(cuentas)
    antes = compartido.instantanea

    compartido.anonimiza(UserId.generate(), "Jugador")

    assert compartido.instantanea == antes and compartido.player_ids == cuentas
    compartido.marcar_sin_destino(AHORA)
    compartido.anonimiza(cuentas[0], "Jugador")
    assert compartido.instantanea is None


@pytest.mark.parametrize("que", ["kind", "scope"])
def test_m3_share_of_an_unknown_kind_or_scope_has_no_target_and_can_be_anonymized(que):
    """
    Given: un compartido leído con un tipo o un alcance que esta versión no conoce (None)
    When: se mira si tiene destino y se anonimiza a uno de sus jugadores
    Then: sin destino (página genérica), y anonimizar no falla
    """
    compartido = _compartido()
    setattr(compartido, que, None)

    compartido.anonimiza(compartido.player_ids[0], "Jugador")

    assert compartido.sin_destino


def test_g1_share_ids_sort_by_their_uuid():
    """
    Given: dos ids de compartido
    When: se ordenan (SQLAlchemy ordena por clave primaria al guardar varios a la vez, p. ej.
        al anonimizar a quien borra su cuenta en dos compartidos)
    Then: por su UUID, sin error; con otra cosa, no se comparan
    """
    menor = ShareId(UUID("00000000-0000-4000-8000-000000000001"))
    mayor = ShareId(UUID("00000000-0000-4000-8000-000000000002"))

    assert sorted([mayor, menor]) == [menor, mayor]
    assert ShareId.__lt__(menor, "x") is NotImplemented
