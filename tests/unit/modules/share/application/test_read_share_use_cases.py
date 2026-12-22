"""
Leer un compartido sin sesión: la ficha pública y la imagen (ADR-069, bloques C y D).

| Caso | Situación                                         | Resultado                           |
|------|---------------------------------------------------|-------------------------------------|
| C1   | Válido, sin sesión                                | OK con textos e imagen, sin `open`  |
| C2   | Válido, con sesión                                | Además `open_path` al torneo        |
| C3   | El destino ya no existe                           | GONE, y se vacía la instantánea     |
| C3   | Ya marcado sin destino                            | GONE sin preguntar al destino       |
| C5   | Referencia que no existe                          | ShareNotFoundError                  |
| C6   | Referencia con mala forma                         | ShareNotFoundError sin tocar la base|
| D1   | Imagen de uno válido, cada tema                   | Los bytes del pintor, con su tema   |
| D9   | Imagen de uno sin destino o inexistente           | ShareNotFoundError                  |
| D22  | Idioma en: los textos de la ficha                 | En inglés                           |
| D31  | La misma imagen otra vez                          | De la caché del proceso, sin pintar |
| D8   | HEAD (sin pintar) de una no pintada / pintada     | Nada, sin pintar / la de la caché   |
| D9   | En la caché pero su destino ya no existe          | ShareNotFoundError                  |
| R1   | Estadísticas: las abre quien las compartió        | `/stats`, sin preguntar al perfil   |
| R2   | Estadísticas: las abre otro que ve su perfil      | `/players/{quien las compartió}`    |
| R3   | Estadísticas: otro que no llega (inactiva, el     | Sin `open_path`                     |
|      | dueño le bloqueó)                                 |                                     |
| R4   | Estadísticas sin sesión                           | Sin `open_path`, sin preguntar      |
| R5   | Otro alcance                                      | Su ruta, sin preguntar al perfil    |
"""

import hashlib
from dataclasses import replace
from datetime import date, datetime
from uuid import UUID, uuid4

import pytest

from src.modules.share.application.dto.share_dto import (
    EstadoDelCompartido,
    PublicShareRequestDTO,
    ShareImageRequestDTO,
)
from src.modules.share.application.exceptions import ShareNotFoundError
from src.modules.share.application.ports.lectura_port import (
    Destino,
    IDestinosDeLosCompartidos,
    IPerfilesALaVista,
)
from src.modules.share.application.ports.servicios_port import (
    IPintorDeImagenes,
    IReferenciasDeLosCompartidos,
)
from src.modules.share.application.services.cache_de_imagenes import CacheDeImagenes
from src.modules.share.application.use_cases.get_public_share_use_case import (
    GetPublicShareUseCase,
)
from src.modules.share.application.use_cases.get_share_image_use_case import (
    GetShareImageUseCase,
)
from src.modules.share.domain.entities.share import Share
from src.modules.share.domain.value_objects.instantanea import (
    EstadisticasDelPerfil,
    EstadoDelJuego,
    Instantanea,
    MarcadorRyder,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.share.infrastructure.persistence.in_memory import InMemoryShareUnitOfWork
from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.user_id import UserId

REFERENCIA = "R" * 32
TORNEO = uuid4()


class _Referencias(IReferenciasDeLosCompartidos):
    def __init__(self):
        self.huellas_pedidas = 0

    def nueva(self) -> str:
        return REFERENCIA

    def huella(self, referencia: str) -> str | None:
        self.huellas_pedidas += 1
        return hashlib.sha256(referencia.encode()).hexdigest() if len(referencia) == 32 else None


class _Destinos(IDestinosDeLosCompartidos):
    def __init__(self, existe: bool = True):
        self.existe = existe
        self.preguntas = 0

    async def pantalla_de(self, scope: ShareScope, target_id: UUID) -> Destino | None:
        self.preguntas += 1
        return Destino(f"/competitions/{TORNEO}") if self.existe else None


class _Perfiles(IPerfilesALaVista):
    def __init__(self, se_ve: bool = True):
        self.lo_ve = se_ve
        self.preguntas: list[tuple[UUID, UUID]] = []

    async def se_ve(self, quien_mira: UUID, cuenta: UUID) -> bool:
        self.preguntas.append((quien_mira, cuenta))
        return self.lo_ve


class _Pintor(IPintorDeImagenes):
    def __init__(self):
        self.pintadas: list[tuple] = []

    async def pinta(self, instantanea, kind, scope, tema, idioma, zona) -> bytes:
        self.pintadas.append((instantanea, scope, tema, idioma, zona))
        return f"PNG-{tema.value}".encode()


def _compartido(idioma: Language = Language.ES, estadisticas: bool = False) -> Share:
    dueno = UserId.generate()
    return Share.crear(
        huella=hashlib.sha256(REFERENCIA.encode()).hexdigest(),
        kind=ShareKind.STATS if estadisticas else ShareKind.STANDINGS,
        scope=ShareScope.PROFILE if estadisticas else ShareScope.OVERALL,
        # Unas estadísticas tienen por destino la cuenta de quien las comparte
        target_id=dueno.value if estadisticas else TORNEO,
        shared_by=dueno,
        theme=Theme.DARK,
        idioma=idioma,
        zona="Europe/Madrid",
        instantanea=Instantanea(
            titulo="Copa de Invierno",
            subtitulo="Ryder Cup",
            dia=date(2026, 12, 13),
            estado=EstadoDelJuego.LIVE,
            momento=datetime(2026, 12, 13, 12, 40),
            quien_comparte="Agustín",
            contenido=(
                EstadisticasDelPerfil(14.2, -1.3, 76, 23, 41)
                if estadisticas
                else MarcadorRyder("Norte", "Sur", 8.5, 5.5)
            ),
        ),
        player_ids=(),
        ahora=datetime(2026, 12, 13, 12, 40),
    )


class _Escena:
    def __init__(
        self,
        existe: bool = True,
        idioma: Language = Language.ES,
        estadisticas: bool = False,
        se_ve: bool = True,
    ):
        self.uow = InMemoryShareUnitOfWork()
        self.compartido = _compartido(idioma, estadisticas)
        self.uow.shares._por_huella[self.compartido.huella] = self.compartido
        self.destinos = _Destinos(existe)
        self.referencias = _Referencias()
        self.perfiles = _Perfiles(se_ve)
        self.pintor = _Pintor()
        self.cache = CacheDeImagenes(tope=2)

    async def ficha(self, referencia=REFERENCIA, viewer=None):
        return await GetPublicShareUseCase(
            self.uow, self.destinos, self.referencias, self.perfiles
        ).execute(PublicShareRequestDTO(referencia=referencia, viewer_id=viewer))

    async def imagen(self, tema=Theme.LIGHT, referencia=REFERENCIA, pintar=True):
        respuesta = await GetShareImageUseCase(
            self.uow, self.destinos, self.referencias, self.pintor, self.cache
        ).execute(ShareImageRequestDTO(referencia=referencia, theme=tema, pintar=pintar))
        return respuesta.datos


async def test_c1_public_share_without_session_gives_texts_and_image_only():
    """
    Given: un compartido vivo
    When: lo abre alguien sin sesión
    Then: OK con etiqueta, chip, título, titular e imagen de su tema; sin `open_path`
    """
    escena = _Escena()

    ficha = await escena.ficha()

    assert ficha.state is EstadoDelCompartido.OK
    assert (ficha.kind, ficha.scope, ficha.theme) == (
        ShareKind.STANDINGS,
        ShareScope.OVERALL,
        Theme.DARK,
    )
    assert ficha.label == "Clasificación general"
    assert ficha.chip == "En juego · 13:40"
    assert ficha.title == "Copa de Invierno"
    assert ficha.sharer_name == "Agustín"
    assert "Agustín" in ficha.headline and "Copa de Invierno" in ficha.headline
    assert ficha.image_path == f"/api/v1/shares/{REFERENCIA}/image/v2/dark.png"
    assert ficha.open_path is None


async def test_c2_public_share_with_session_adds_the_target_route():
    """
    Given: un compartido vivo
    When: lo abre alguien con sesión
    Then: además la ruta del torneo, que aplica su propia regla al entrar
    """
    ficha = await _Escena().ficha(viewer=uuid4())

    assert ficha.open_path == f"/competitions/{TORNEO}"


async def test_c3_public_share_whose_target_is_gone_empties_it():
    """
    Given: un compartido cuyo torneo se borró
    When: se abre
    Then: GONE sin textos ni imagen, y la instantánea queda vacía
    """
    escena = _Escena(existe=False)

    ficha = await escena.ficha(viewer=uuid4())

    assert ficha.state is EstadoDelCompartido.GONE
    assert (ficha.label, ficha.image_path, ficha.open_path, ficha.kind) == (None, None, None, None)
    assert escena.compartido.sin_destino and escena.compartido.instantanea is None


async def test_c3_public_share_already_gone_does_not_ask_the_target():
    """
    Given: uno ya marcado sin destino
    When: se abre otra vez
    Then: GONE sin volver a preguntar por el destino
    """
    escena = _Escena(existe=False)
    await escena.ficha()

    await escena.ficha()

    assert escena.destinos.preguntas == 1


async def test_c5_public_share_unknown_raises_not_found():
    """
    Given: una referencia bien formada que no existe
    When: se abre
    Then: ShareNotFoundError
    """
    with pytest.raises(ShareNotFoundError):
        await _Escena().ficha(referencia="X" * 32)


async def test_c6_public_share_malformed_raises_not_found():
    """
    Given: una referencia con mala forma
    When: se abre
    Then: ShareNotFoundError
    """
    with pytest.raises(ShareNotFoundError):
        await _Escena().ficha(referencia="corta")


async def test_d22_public_share_in_english_gives_english_texts():
    """
    Given: un compartido en inglés
    When: se abre
    Then: los textos en inglés, con la hora de 12 horas
    """
    ficha = await _Escena(idioma=Language.EN).ficha()

    assert ficha.label == "Overall standings"
    assert ficha.chip == "Live · 1:40 PM"


@pytest.mark.parametrize(
    ("utc", "esperada"),
    [((11, 5), "Live · 12:05 PM"), ((23, 5), "Live · 12:05 AM"), ((8, 0), "Live · 9:00 AM")],
)
async def test_d22_english_hour_is_the_12_hour_clock_of_madrid(utc, esperada):
    """
    Given: compartido en inglés a esas horas UTC (Madrid, una más en invierno)
    When: se abre
    Then: la hora de 12 horas: mediodía y medianoche son las 12
    """
    escena = _Escena(idioma=Language.EN)
    instantanea = escena.compartido.instantanea
    escena.compartido.instantanea = replace(
        instantanea, momento=instantanea.momento.replace(hour=utc[0], minute=utc[1])
    )

    assert (await escena.ficha()).chip == esperada


@pytest.mark.parametrize("tema", list(Theme))
async def test_d1_image_of_a_live_share_is_painted_with_the_theme(tema):
    """
    Given: un compartido vivo
    When: se pide su imagen con cada tema
    Then: los bytes del pintor, con la instantánea, ese tema, el idioma y la zona guardados
    """
    escena = _Escena()

    datos = await escena.imagen(tema)

    assert datos == f"PNG-{tema.value}".encode()
    ((instantanea, scope, pintado, idioma, zona),) = escena.pintor.pintadas
    assert (scope, pintado, idioma, zona) == (
        ShareScope.OVERALL,
        tema,
        Language.ES,
        "Europe/Madrid",
    )
    assert instantanea is escena.compartido.instantanea


@pytest.mark.parametrize(("existe", "referencia"), [(False, REFERENCIA), (True, "Y" * 32)])
async def test_d9_image_of_a_gone_or_unknown_share_raises_not_found(existe, referencia):
    """
    Given: un compartido sin destino, o una referencia que no existe
    When: se pide la imagen
    Then: ShareNotFoundError y no se pinta nada
    """
    escena = _Escena(existe=existe)

    with pytest.raises(ShareNotFoundError):
        await escena.imagen(referencia=referencia)

    assert escena.pintor.pintadas == []


async def test_d31_same_image_again_comes_from_the_process_cache():
    """
    Given: una imagen ya pintada
    When: se pide otra vez (antes de que Cloudflare la tenga)
    Then: los mismos bytes, sin volver a pintar; el otro tema sí se pinta
    """
    escena = _Escena()
    primera = await escena.imagen(Theme.LIGHT)

    segunda = await escena.imagen(Theme.LIGHT)
    await escena.imagen(Theme.DARK)

    assert primera == segunda
    assert [p[2] for p in escena.pintor.pintadas] == [Theme.LIGHT, Theme.DARK]


async def test_d8_head_never_paints():
    """
    Given: una imagen sin pintar, y luego pintada
    When: se pide sin pintar (un HEAD)
    Then: primero nada y sin pintar; después, la de la caché
    """
    escena = _Escena()

    assert await escena.imagen(pintar=False) is None
    assert escena.pintor.pintadas == []
    pintada = await escena.imagen()
    assert await escena.imagen(pintar=False) == pintada


async def test_d9_cached_image_of_a_gone_target_is_not_served():
    """
    Given: una imagen en la caché cuyo torneo se borra después
    When: se pide
    Then: ShareNotFoundError, aunque estuviera pintada
    """
    escena = _Escena()
    await escena.imagen()
    escena.destinos.existe = False

    with pytest.raises(ShareNotFoundError):
        await escena.imagen()


def test_d31_cache_keeps_only_the_most_recent():
    """
    Given: una caché de dos
    When: se guardan tres (y se lee la primera antes de la tercera)
    Then: se va la que llevaba más sin pedirse
    """
    cache = CacheDeImagenes(tope=2)
    cache.guarda(("a", "light", 1, 0), b"a")
    cache.guarda(("b", "light", 1, 0), b"b")
    cache.lee(("a", "light", 1, 0))

    cache.guarda(("c", "light", 1, 0), b"c")

    assert cache.lee(("b", "light", 1, 0)) is None
    assert cache.lee(("a", "light", 1, 0)) == b"a"
    assert cache.lee(("c", "light", 1, 0)) == b"c"


async def test_d31_cache_does_not_serve_an_image_of_an_older_snapshot():
    """
    Given: una imagen pintada y, después, la instantánea cambia (alguien borró su cuenta y
        su nombre pasó a «Jugador»)
    When: se pide otra vez
    Then: se pinta de nuevo con la instantánea de ahora, nunca la vieja de la caché
    """
    escena = _Escena()
    await escena.imagen()
    instantanea = escena.compartido.instantanea
    escena.compartido.instantanea = replace(instantanea, titulo="Copa de Primavera")

    await escena.imagen()

    assert [p[0].titulo for p in escena.pintor.pintadas] == [
        "Copa de Invierno",
        "Copa de Primavera",
    ]


async def test_c2_target_without_a_screen_gives_no_open_path():
    """
    Given: un compartido cuyo destino existe pero no tiene pantalla que abrir (unas
        estadísticas: son de otro)
    When: lo abre alguien con sesión
    Then: OK, sin `open_path`
    """
    escena = _Escena()

    async def sin_pantalla(scope, target_id):
        return Destino(None)

    escena.destinos.pantalla_de = sin_pantalla

    ficha = await escena.ficha(viewer=uuid4())

    assert ficha.state is EstadoDelCompartido.OK and ficha.open_path is None


def _estadisticas_sin_pantalla(**kwargs) -> _Escena:
    """Unas estadísticas: su destino existe y no tiene pantalla (lo de `DestinosAdapter`)."""
    escena = _Escena(estadisticas=True, **kwargs)

    async def sin_pantalla(scope, target_id):
        return Destino(None)

    escena.destinos.pantalla_de = sin_pantalla
    return escena


async def test_r1_stats_opened_by_their_sharer_open_his_stats():
    """
    Given: unas estadísticas compartidas
    When: las abre, con sesión, quien las compartió
    Then: `/stats`, sin preguntar si su perfil se ve
    """
    escena = _estadisticas_sin_pantalla(se_ve=False)

    ficha = await escena.ficha(viewer=escena.compartido.shared_by.value)

    assert ficha.open_path == "/stats"
    assert escena.perfiles.preguntas == []


async def test_r2_stats_opened_by_someone_else_open_the_sharers_profile():
    """
    Given: unas estadísticas compartidas por alguien cuyo perfil se ve
    When: las abre otro con sesión
    Then: el perfil de quien las compartió; se pregunta por esa pareja
    """
    escena = _estadisticas_sin_pantalla()
    otro, dueno = uuid4(), escena.compartido.shared_by.value

    ficha = await escena.ficha(viewer=otro)

    assert ficha.open_path == f"/players/{dueno}"
    assert escena.perfiles.preguntas == [(otro, dueno)]


async def test_r3_stats_of_someone_whose_profile_is_not_seen_open_nothing():
    """
    Given: unas estadísticas de una cuenta no activa, o cuyo dueño bloqueó a quien mira
    When: las abre otro con sesión
    Then: OK, sin `open_path`
    """
    ficha = await _estadisticas_sin_pantalla(se_ve=False).ficha(viewer=uuid4())

    assert ficha.state is EstadoDelCompartido.OK and ficha.open_path is None


async def test_r4_stats_without_session_open_nothing_and_ask_nothing():
    """
    Given: unas estadísticas compartidas
    When: las abre alguien sin sesión
    Then: sin `open_path`, sin preguntar por el perfil
    """
    escena = _estadisticas_sin_pantalla()

    ficha = await escena.ficha()

    assert ficha.state is EstadoDelCompartido.OK and ficha.open_path is None
    assert escena.perfiles.preguntas == []


async def test_r5_other_scopes_keep_their_route_without_asking_for_a_profile():
    """
    Given: una clasificación de un torneo, que comparte su dueño
    When: la abre él mismo con sesión
    Then: la ruta de su destino (no `/stats`), sin preguntar por el perfil
    """
    escena = _Escena()

    ficha = await escena.ficha(viewer=escena.compartido.shared_by.value)

    assert ficha.open_path == f"/competitions/{TORNEO}"
    assert escena.perfiles.preguntas == []
