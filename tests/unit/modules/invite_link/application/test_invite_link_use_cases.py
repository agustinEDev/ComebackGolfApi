"""
Los enlaces de invitación por WhatsApp, en la aplicación (ADR-066, tabla del 10 dic 2026).

| Caso | Situación                                          | Resultado                                |
|------|----------------------------------------------------|------------------------------------------|
| E1   | El creador pide su enlace                          | Se crea; pedirlo otra vez da el mismo    |
| E2   | Otro lo pide (o el destino no existe)              | InviteLinkNotFoundError                  |
| E3   | El creador saca otro                               | El viejo deja de valer, el nuevo vale    |
| E4   | El creador lo anula                                | Deja de valer                            |
| E5   | Otro intenta sacar otro o anularlo                 | InviteLinkNotFoundError                  |
| P1   | Vista previa de uno válido                         | Nombre de pila, destino, fecha, campo,   |
|      |                                                    | formato, plazas, estado                  |
| P2   | Token manipulado o de un enlace que no existe      | El mismo InviteLinkNotFoundError         |
| P3   | Destino cerrado / lleno / enlace anulado           | Lo dice el estado                        |
| U1   | Entrar en un destino abierto                       | Entra, con el enlace; se avisa al creador|
| U2   | Ya estaba dentro                                   | `already_in`, sin aviso                  |
| U4   | Lleno o cerrado                                    | No disponible con su motivo              |
| U9   | El creador con su propio enlace                    | No disponible: OWN_LINK                  |
| U10  | Bloqueado por el creador                           | No disponible: CLOSED (sin delatarlo)    |
| U12  | Enlace anulado                                     | No disponible: REVOKED                   |
| U14  | Falla el aviso al creador                          | Ha entrado igual                         |
| P4   | Creador desactivado o borrado                      | CLOSED, sin su nombre                    |
| P5   | Fecha de una partida                               | En la zona del creador (Madrid si no)    |
| E6   | Sacar otro desde uno anulado                       | Uno nuevo, vivo                          |
| E7   | Sacar otro con el destino borrado                  | InviteLinkNotFoundError                  |
| U15  | Anulado entre la lectura y la entrada              | REVOKED: se decide con la fila bloqueada |
| H1   | Ocupar un hueco de una partida                     | Lo ocupa; aviso con el nombre del hueco  |
| H2   | Ocuparlo terminada                                 | Aviso que suena (por si es un impostor); |
|      |                                                    | lo suyo se publica después de guardar    |
| H3   | Ocupado / ya juega                                 | SLOT_TAKEN / ALREADY_PLAYING             |
| H4   | Un hueco con el enlace de un torneo                | CLOSED, sin tocar el torneo              |
| H5   | Ya lo había ocupado                                | `already_in`, sin aviso                  |
| H6   | Ocupar con el creador desactivado o bloqueado      | CLOSED                                   |
| P6   | Vista previa de una partida con huecos             | Los huecos; ninguno si no deja entrar    |
| AP1  | El organizador pide aprobar cada entrada           | El enlace y su vista previa lo dicen;    |
|      |                                                    | lo apaga cuando quiere                   |
| AP2  | Otro usuario / partida rápida / enlace anulado     | 404 / no se puede / REVOKED              |
| AP3  | Sacar otro enlace                                  | Se conserva                              |
| AP4  | Entrar con él encendido                            | Se lo pide al destino; pendiente: sin    |
|      |                                                    | aviso de «se ha unido»                   |
"""

import logging
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from src.modules.invite_link.application.dto.invite_link_dto import (
    GetMyInviteLinkRequestDTO,
    InviteLinkActionRequestDTO,
    JoinByInviteLinkRequestDTO,
    PreviewInviteLinkRequestDTO,
    SetInviteLinkApprovalRequestDTO,
)
from src.modules.invite_link.application.exceptions import (
    InviteLinkApprovalNotSupportedError,
    InviteLinkNotAvailableError,
    InviteLinkNotFoundError,
    MotivoNoDisponible,
)
from src.modules.invite_link.application.ports.bloqueos_port import IBloqueosDeLosEnlaces
from src.modules.invite_link.application.ports.destinos_port import (
    DestinoNoDisponibleError,
    EntradaEnElDestino,
    FichaDelDestino,
    HuecoNoDisponibleError,
    HuecoReservado,
    IDestinosDeLosEnlaces,
)
from src.modules.invite_link.application.ports.invite_link_signer_port import IInviteLinkSigner
from src.modules.invite_link.application.use_cases.get_my_invite_link_use_case import (
    GetMyInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.join_by_invite_link_use_case import (
    JoinByInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.preview_invite_link_use_case import (
    PreviewInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.revoke_invite_link_use_case import (
    RevokeInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.rotate_invite_link_use_case import (
    RotateInviteLinkUseCase,
)
from src.modules.invite_link.application.use_cases.set_invite_link_approval_use_case import (
    SetInviteLinkApprovalUseCase,
)
from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.invite_link.infrastructure.persistence.in_memory.in_memory_invite_link_unit_of_work import (
    InMemoryInviteLinkUnitOfWork,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada
from src.shared.domain.value_objects.motivo_del_hueco import MotivoDelHueco

pytestmark = pytest.mark.asyncio

SITIO = "https://www.comebackgolf.com"
COMP = InviteTargetKind.COMPETITION
QM = InviteTargetKind.QUICK_MATCH


class _Firma(IInviteLinkSigner):
    """Un token de mentira: «t-<id>»."""

    def sign(self, link_id: InviteLinkId) -> str:
        return f"t-{link_id.value}"

    def verify(self, token: str) -> InviteLinkId | None:
        if not token.startswith("t-"):
            return None
        try:
            return InviteLinkId(token[2:])
        except ValueError:
            return None


class _Destinos(IDestinosDeLosEnlaces):
    def __init__(self, creador: UserId):
        self.creador = creador
        self.fichas: dict[UUID, FichaDelDestino] = {}
        self.dentro: set[UserId] = set()
        self.entradas: list[tuple] = []
        self.no_disponible: EstadoDeLaEntrada | None = None
        self.hueco_no_disponible: str | None = None
        self.reclamados: list[tuple] = []
        self.con_aprobacion: list[bool] = []
        self.terminada = False
        self.publicadas: list[tuple] = []
        self.aprobadas_solas: list[tuple] = []
        self.pedidas: set = set()
        self.invitados: set = set()
        self.falla_al_aprobar = False
        self.entran_solas: list = []
        self.falla_al_publicar = False

    def alta(
        self,
        estado=EstadoDeLaEntrada.OPEN,
        dia=date(2026, 12, 20),
        instante=None,
        jugadores=(),
        huecos=(),
        aprobacion=True,
    ) -> UUID:
        target = uuid4()
        self.fichas[target] = FichaDelDestino(
            approval_allowed=aprobacion,
            reserved_slots=tuple(huecos),
            players=frozenset(jugadores),
            creator_id=self.creador,
            name="Copa de Invierno",
            date=dia,
            played_at=instante,
            course_name="La Reserva",
            format="STABLEFORD",
            free_places=10,
            state=estado,
        )
        return target

    async def ficha(self, kind, target_id, viewer=None):
        ficha = self.fichas.get(target_id)
        if ficha is None or viewer is None:
            return ficha
        return replace(ficha, viewer_invited=viewer in self.invitados)

    async def entrar(self, kind, target_id, user_id, link_id, requires_approval=False):
        if self.no_disponible is not None:
            raise DestinoNoDisponibleError(self.no_disponible)
        self.entradas.append((kind, target_id, user_id, link_id))
        self.con_aprobacion.append(requires_approval)
        if requires_approval:
            # Una solicitud no está dentro; la segunda vez, la misma
            otra_vez = user_id in self.pedidas
            self.pedidas.add(user_id)
            return EntradaEnElDestino(
                already_in=False, pending_approval=True, repeated_request=otra_vez
            )
        ya = user_id in self.dentro
        self.dentro.add(user_id)
        return EntradaEnElDestino(already_in=ya)

    async def reclamar(self, kind, target_id, user_id, link_id, participant_id):
        if self.hueco_no_disponible is not None:
            raise HuecoNoDisponibleError(self.hueco_no_disponible)
        if self.no_disponible is not None:
            raise DestinoNoDisponibleError(self.no_disponible)
        ya = user_id in self.dentro
        self.dentro.add(user_id)
        self.reclamados.append((kind, target_id, user_id, link_id, participant_id))
        return EntradaEnElDestino(already_in=ya, slot_name="Juan Pérez", finished=self.terminada)

    async def aprueba_las_solicitudes(self, kind, target_id, organizador, link_id):
        self.aprobadas_solas.append((kind, target_id, organizador, link_id))
        if self.falla_al_aprobar:
            raise RuntimeError("Base de datos caída")
        return list(self.entran_solas)

    async def publica_lo_ocupado(self, kind, target_id, user_id):
        # Apunta el intento antes de fallar: así se ve que se intentó
        self.publicadas.append((kind, target_id, user_id))
        if self.falla_al_publicar:
            raise RuntimeError("Actividad caída")


class _Bloqueos(IBloqueosDeLosEnlaces):
    def __init__(self):
        self.parejas: set[frozenset] = set()

    async def hay_bloqueo(self, uno, otros):
        return any(frozenset({uno, otro}) in self.parejas for otro in otros)


class _Aviso:
    def __init__(self, falla=False):
        self.avisados: list = []
        self.huecos: list = []
        self.pendientes: list = []
        self.silenciosos: list = []
        self.admitidos_en: list = []
        self.falla = falla

    async def entro(
        self, link, ficha, jugador, hueco=None, pendiente=False, silencioso=False, admitido_en=None
    ):
        self.silenciosos.append(silencioso)
        self.admitidos_en.append(admitido_en)
        if self.falla:
            raise RuntimeError("Actividad caída")
        self.avisados.append((link.id, jugador))
        self.huecos.append(hueco)
        self.pendientes.append(pendiente)


class _Usuarios(SimpleNamespace):
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None


class _Escena:
    def __init__(self):
        self.creador = UserId.generate()
        self.uow = InMemoryInviteLinkUnitOfWork()
        self.firma = _Firma()
        self.destinos = _Destinos(self.creador)
        self.bloqueos = _Bloqueos()
        self.aviso = _Aviso()
        creador = self.creador

        # El creador, con su alias (la regla única del nombre: `display_name`)
        self.cuenta = SimpleNamespace(
            first_name="Agustín", display_name="Agus", is_active=True, time_zone=None
        )
        escena = self

        class _Repo:
            async def find_by_id(self, user_id):
                return escena.cuenta if user_id == creador else None

            async def lock_active(self, user_id):
                """Crear y sacar otro bloquean la cuenta de su creador (ADR-059)."""
                escena.bloqueadas.append(user_id)
                return user_id != creador or escena.cuenta.is_active

        self.bloqueadas: list[UserId] = []
        self.usuarios = _Usuarios(users=_Repo())

    async def mio(self, target, quien=None, kind=COMP):
        return await GetMyInviteLinkUseCase(
            self.uow, self.destinos, self.firma, SITIO, self.usuarios
        ).execute(
            GetMyInviteLinkRequestDTO(
                user_id=(quien or self.creador).value, target_kind=kind, target_id=target
            )
        )

    async def ver(self, token, quien=None):
        return await PreviewInviteLinkUseCase(
            self.uow, self.destinos, self.firma, self.usuarios
        ).execute(
            PreviewInviteLinkRequestDTO(
                token=token, viewer_id=quien.value if quien is not None else None
            )
        )

    async def entrar(self, token, quien, hueco=None):
        return await JoinByInviteLinkUseCase(
            self.uow, self.destinos, self.firma, self.bloqueos, self.aviso, self.usuarios
        ).execute(
            JoinByInviteLinkRequestDTO(token=token, user_id=quien.value, participant_id=hueco)
        )

    async def otro(self, link_id, quien=None):
        return await RotateInviteLinkUseCase(
            self.uow, self.destinos, self.firma, SITIO, self.usuarios
        ).execute(
            InviteLinkActionRequestDTO(user_id=(quien or self.creador).value, link_id=link_id)
        )

    async def aprobacion(self, link_id, valor, quien=None):
        return await SetInviteLinkApprovalUseCase(
            self.uow, self.destinos, self.firma, SITIO, self.usuarios, self.aviso
        ).execute(
            SetInviteLinkApprovalRequestDTO(
                user_id=(quien or self.creador).value, link_id=link_id, requires_approval=valor
            )
        )

    async def anular(self, link_id, quien=None):
        return await RevokeInviteLinkUseCase(self.uow).execute(
            InviteLinkActionRequestDTO(user_id=(quien or self.creador).value, link_id=link_id)
        )


@pytest.fixture
def escena():
    return _Escena()


async def test_get_my_link_creates_once_and_returns_same_after(escena):
    """
    Given: un torneo del creador sin enlace
    When: lo pide dos veces
    Then: la primera se crea y la segunda devuelve el mismo, con su dirección del sitio
    """
    torneo = escena.destinos.alta()

    primero = await escena.mio(torneo)
    segundo = await escena.mio(torneo)

    assert primero.id == segundo.id
    assert primero.token == f"t-{primero.id}"
    assert primero.url == f"{SITIO}/i/{primero.token}"
    assert primero.target_id == torneo


async def test_get_my_link_by_other_user_raises_not_found(escena):
    """
    Given: un torneo del creador, y otro que no existe
    When: otro usuario pide su enlace, o el creador el del que no existe
    Then: InviteLinkNotFoundError en los dos
    """
    torneo = escena.destinos.alta()

    with pytest.raises(InviteLinkNotFoundError):
        await escena.mio(torneo, quien=UserId.generate())
    with pytest.raises(InviteLinkNotFoundError):
        await escena.mio(uuid4())


async def test_rotate_link_invalidates_old_and_new_one_works(escena):
    """
    Given: un enlace vivo
    When: el creador saca otro
    Then: el viejo dice REVOKED, el nuevo es distinto y es el que da «mi enlace»
    """
    torneo = escena.destinos.alta()
    viejo = await escena.mio(torneo)

    nuevo = await escena.otro(viejo.id)

    assert nuevo.id != viejo.id
    assert (await escena.ver(viejo.token)).state == "REVOKED"
    assert (await escena.ver(nuevo.token)).state == "OPEN"
    assert (await escena.mio(torneo)).id == nuevo.id


async def test_revoke_link_stops_it_working(escena):
    """
    Given: un enlace vivo
    When: el creador lo anula
    Then: entrar con él no es posible (REVOKED) y pedir «mi enlace» da uno nuevo
    """
    torneo = escena.destinos.alta()
    enlace = await escena.mio(torneo)

    await escena.anular(enlace.id)

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, UserId.generate())
    assert error.value.reason is MotivoNoDisponible.REVOKED
    assert (await escena.mio(torneo)).id != enlace.id


async def test_rotate_or_revoke_by_other_user_raises_not_found(escena):
    """
    Given: el enlace del creador
    When: otro usuario intenta sacar otro o anularlo
    Then: InviteLinkNotFoundError, y el enlace sigue valiendo
    """
    enlace = await escena.mio(escena.destinos.alta())
    intruso = UserId.generate()

    with pytest.raises(InviteLinkNotFoundError):
        await escena.otro(enlace.id, quien=intruso)
    with pytest.raises(InviteLinkNotFoundError):
        await escena.anular(enlace.id, quien=intruso)
    assert (await escena.ver(enlace.token)).state == "OPEN"


async def test_preview_valid_link_shows_inviter_display_name_and_target(escena):
    """
    Given: un enlace vivo a un torneo abierto
    When: se ve sin sesión
    Then: el nombre de pila de quien invita y lo justo del torneo
    """
    enlace = await escena.mio(escena.destinos.alta())

    vista = await escena.ver(enlace.token)

    assert vista.inviter_name == "Agus"
    assert vista.target_kind is COMP
    assert vista.target_name == "Copa de Invierno"
    assert vista.date == date(2026, 12, 20)
    assert vista.course_name == "La Reserva"
    assert vista.format == "STABLEFORD"
    assert vista.free_places == 10
    assert vista.state == "OPEN"


@pytest.mark.parametrize(
    "token", ["t-manipulado", "basura", "t-6f1c2b9e-1d2c-4b8a-9f3e-2a1b3c4d5e6f"]
)
async def test_preview_bad_or_unknown_token_raises_same_not_found(escena, token):
    """
    Given: un token manipulado, sin forma o de un enlace que no existe
    When: se ve
    Then: el mismo InviteLinkNotFoundError
    """
    with pytest.raises(InviteLinkNotFoundError):
        await escena.ver(token)


@pytest.mark.parametrize("estado", [EstadoDeLaEntrada.CLOSED, EstadoDeLaEntrada.FULL])
async def test_preview_closed_or_full_target_says_so(escena, estado):
    """
    Given: un enlace a un destino cerrado o lleno
    When: se ve
    Then: lo dice el estado
    """
    enlace = await escena.mio(escena.destinos.alta(estado))

    assert (await escena.ver(enlace.token)).state == estado.value


async def test_join_open_target_enters_with_link_and_notifies_creator(escena):
    """
    Given: un enlace vivo a un destino abierto
    When: alguien con sesión entra
    Then: entra con ese enlace apuntado y se avisa al creador
    """
    torneo = escena.destinos.alta()
    enlace = await escena.mio(torneo)
    juan = UserId.generate()

    respuesta = await escena.entrar(enlace.token, juan)

    assert respuesta.already_in is False
    assert respuesta.target_id == torneo
    assert escena.destinos.entradas == [(COMP, torneo, juan, enlace.id)]
    assert escena.aviso.avisados == [(InviteLinkId(enlace.id), juan)]


async def test_join_twice_is_idempotent_without_second_notice(escena):
    """
    Given: alguien que ya entró con el enlace
    When: vuelve a entrar
    Then: `already_in` y el creador no recibe otro aviso
    """
    enlace = await escena.mio(escena.destinos.alta())
    juan = UserId.generate()
    await escena.entrar(enlace.token, juan)

    respuesta = await escena.entrar(enlace.token, juan)

    assert respuesta.already_in is True
    assert len(escena.aviso.avisados) == 1


@pytest.mark.parametrize("motivo", [EstadoDeLaEntrada.FULL, EstadoDeLaEntrada.CLOSED])
async def test_join_full_or_closed_target_is_not_available(escena, motivo):
    """
    Given: un destino que no deja entrar (lleno o cerrado)
    When: alguien entra con el enlace
    Then: no disponible con ese motivo, sin aviso
    """
    enlace = await escena.mio(escena.destinos.alta())
    escena.destinos.no_disponible = motivo

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, UserId.generate())

    assert error.value.reason.value == motivo.value
    assert escena.aviso.avisados == []


async def test_join_own_link_is_not_available_own_link(escena):
    """
    Given: el enlace del creador
    When: el propio creador entra con él
    Then: no disponible (OWN_LINK) y no entra
    """
    enlace = await escena.mio(escena.destinos.alta())

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, escena.creador)

    assert error.value.reason is MotivoNoDisponible.OWN_LINK
    assert escena.destinos.entradas == []


async def test_join_blocked_by_creator_answers_closed(escena):
    """
    Given: alguien con un bloqueo con el creador
    When: entra con el enlace
    Then: no disponible como CLOSED (no se delata el bloqueo) y no entra
    """
    enlace = await escena.mio(escena.destinos.alta())
    juan = UserId.generate()
    escena.bloqueos.parejas.add(frozenset({escena.creador, juan}))

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, juan)

    assert error.value.reason is MotivoNoDisponible.CLOSED
    assert escena.destinos.entradas == []


async def test_join_with_bad_token_raises_not_found(escena):
    """
    Given: un token manipulado
    When: alguien entra con él
    Then: InviteLinkNotFoundError
    """
    with pytest.raises(InviteLinkNotFoundError):
        await escena.entrar("t-manipulado", UserId.generate())


async def test_join_when_notice_fails_still_enters(escena):
    """
    Given: Actividad caída
    When: alguien entra con el enlace
    Then: ha entrado igual: el aviso es accesorio
    """
    enlace = await escena.mio(escena.destinos.alta())
    escena.aviso.falla = True
    juan = UserId.generate()

    respuesta = await escena.entrar(enlace.token, juan)

    assert respuesta.already_in is False
    assert juan in escena.destinos.dentro


async def test_preview_and_join_with_inactive_creator_say_closed_without_name(escena):
    """
    Given: el enlace de un creador con la cuenta desactivada (o borrada: inactiva)
    When: se ve y se intenta entrar
    Then: CLOSED y sin su nombre; entrar, no disponible CLOSED (se puede reactivar: no es
          REVOKED)
    """
    enlace = await escena.mio(escena.destinos.alta())
    escena.cuenta.is_active = False

    vista = await escena.ver(enlace.token)
    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, UserId.generate())

    assert (vista.state, vista.inviter_name) == ("CLOSED", None)
    assert error.value.reason is MotivoNoDisponible.CLOSED
    assert escena.destinos.entradas == []


async def test_preview_of_quick_match_dates_it_in_creator_zone(escena):
    """
    Given: una partida que se juega el 19 dic a las 23:30 UTC, y su creador sin zona
    When: se ve
    Then: la fecha es el 20 dic: en Madrid ya es ese día (la zona por defecto)
    """
    from datetime import datetime

    enlace = await escena.mio(
        escena.destinos.alta(dia=None, instante=datetime(2026, 12, 19, 23, 30))
    )

    assert (await escena.ver(enlace.token)).date == date(2026, 12, 20)


async def test_preview_of_quick_match_uses_creator_time_zone(escena):
    """
    Given: la misma partida y el creador en Nueva York
    When: se ve
    Then: la fecha es el 19 dic, la de su zona
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo

    escena.cuenta.time_zone = SimpleNamespace(zona=ZoneInfo("America/New_York"))
    enlace = await escena.mio(
        escena.destinos.alta(dia=None, instante=datetime(2026, 12, 19, 23, 30))
    )

    assert (await escena.ver(enlace.token)).date == date(2026, 12, 19)


async def test_rotate_revoked_link_gives_new_live_one(escena):
    """
    Given: un enlace anulado (sin ninguno vivo)
    When: el creador saca otro desde él
    Then: hay uno nuevo y vivo: «sacar otro» siempre deja un enlace que vale
    """
    torneo = escena.destinos.alta()
    viejo = await escena.mio(torneo)
    await escena.anular(viejo.id)

    nuevo = await escena.otro(viejo.id)

    assert (await escena.ver(nuevo.token)).state == "OPEN"
    assert (await escena.mio(torneo)).id == nuevo.id


async def test_rotate_when_target_gone_or_not_his_anymore_raises_not_found(escena):
    """
    Given: un enlace cuyo destino se borró
    When: el creador intenta sacar otro
    Then: InviteLinkNotFoundError
    """
    torneo = escena.destinos.alta()
    enlace = await escena.mio(torneo)
    del escena.destinos.fichas[torneo]

    with pytest.raises(InviteLinkNotFoundError):
        await escena.otro(enlace.id)


async def test_join_with_link_revoked_meanwhile_is_revoked(escena):
    """
    Given: un enlace vivo que se anula justo antes de entrar (entre la primera lectura y
           la que bloquea su fila)
    When: alguien entra
    Then: REVOKED y no entra: se decide con la fila bloqueada
    """
    enlace = await escena.mio(escena.destinos.alta())
    repo = escena.uow.invite_links
    original = repo.find_by_id_for_share

    async def anulado_entre_medias(link_id):
        link = await original(link_id)
        link.revoke(datetime(2026, 12, 10, 9, 0))
        return link

    repo.find_by_id_for_share = anulado_entre_medias

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, UserId.generate())

    assert error.value.reason is MotivoNoDisponible.REVOKED
    assert escena.destinos.entradas == []


async def test_rotate_from_old_link_revokes_current_live_and_creates_new(escena):
    """
    Given: un enlace viejo (ya sustituido) y el vivo que lo sustituyó
    When: el creador saca otro desde el viejo
    Then: el que estaba vivo queda anulado y hay uno nuevo distinto: nunca dos vivos
    """
    torneo = escena.destinos.alta()
    viejo = await escena.mio(torneo)
    vivo = await escena.otro(viejo.id)

    nuevo = await escena.otro(viejo.id)

    assert nuevo.id not in (viejo.id, vivo.id)
    assert (await escena.ver(vivo.token)).state == "REVOKED"
    assert (await escena.ver(nuevo.token)).state == "OPEN"


async def test_revoke_twice_is_harmless(escena):
    """
    Given: un enlace vivo
    When: se anula dos veces
    Then: no falla y sigue anulado (como retirar una invitación, sin respuesta)
    """
    enlace = await escena.mio(escena.destinos.alta())

    await escena.anular(enlace.id)
    await escena.anular(enlace.id)

    assert (await escena.ver(enlace.token)).state == "REVOKED"


async def test_preview_of_revoked_link_says_only_kind_and_state(escena):
    """
    Given: un enlace anulado
    When: se ve
    Then: solo su tipo y REVOKED: ni quién invita ni nada del destino (M1)
    """
    enlace = await escena.mio(escena.destinos.alta())
    await escena.anular(enlace.id)

    vista = await escena.ver(enlace.token)

    assert vista.model_dump(exclude={"target_kind", "state", "token"}) == {
        "inviter_name": None,
        "target_name": None,
        "date": None,
        "course_name": None,
        "format": None,
        "free_places": None,
        # Ni los huecos reservados de una partida, ni si pide aprobar (ADR-066)
        "reserved_slots": [],
        "requires_approval": False,
    }
    assert vista.state == "REVOKED"


async def test_preview_returns_canonical_token(escena):
    """
    Given: un enlace vivo
    When: se ve con su token
    Then: la vista devuelve el token que firma el servidor (la tarjeta no lo recalcula)
    """
    enlace = await escena.mio(escena.destinos.alta())

    assert (await escena.ver(enlace.token)).token == enlace.token


async def test_join_quick_match_blocked_with_any_player_is_closed(escena):
    """
    Given: una partida con el creador y Bea dentro; Juan tiene un bloqueo con Bea
    When: Juan entra con el enlace
    Then: CLOSED (B1): en una partida se juega con todos, no solo con el creador
    """
    bea, juan = UserId.generate(), UserId.generate()
    partida = escena.destinos.alta(jugadores=(escena.creador, bea))
    enlace = await escena.mio(partida, kind=InviteTargetKind.QUICK_MATCH)
    escena.bloqueos.parejas.add(frozenset({bea, juan}))

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, juan)

    assert error.value.reason is MotivoNoDisponible.CLOSED


async def test_join_tournament_blocked_with_other_player_enters(escena):
    """
    Given: un torneo con Bea inscrita; Juan tiene un bloqueo con Bea (no con el creador)
    When: Juan entra con el enlace
    Then: entra: en un torneo solo cuenta el bloqueo con el creador
    """
    bea, juan = UserId.generate(), UserId.generate()
    torneo = escena.destinos.alta(jugadores=(escena.creador, bea))
    enlace = await escena.mio(torneo)
    escena.bloqueos.parejas.add(frozenset({bea, juan}))

    respuesta = await escena.entrar(enlace.token, juan)

    assert respuesta.already_in is False


async def test_join_rotate_and_revoke_leave_audit_trace(escena, caplog):
    """
    Given: un enlace
    When: se crea, se entra con él, se saca otro y se anula
    Then: cada paso deja su traza (id del enlace, destino y usuario), sin datos personales
          ni el token
    """

    caplog.set_level(logging.INFO, logger="src.modules.invite_link")
    torneo = escena.destinos.alta()
    enlace = await escena.mio(torneo)
    juan = UserId.generate()
    await escena.entrar(enlace.token, juan)
    nuevo = await escena.otro(enlace.id)
    await escena.anular(nuevo.id)

    trazas = [
        r.getMessage() for r in caplog.records if r.name.startswith("src.modules.invite_link")
    ]
    for accion in ("created", "joined", "rotated", "revoked"):
        assert any(accion in t for t in trazas), (accion, trazas)
    unida = next(t for t in trazas if "joined" in t)
    assert str(enlace.id) in unida and str(torneo) in unida and str(juan.value) in unida
    assert all("Agus" not in t for t in trazas)
    # Ni el token: quien lo tiene entra (solo ids, CodeRabbit en #157)
    assert all(enlace.token not in t and nuevo.token not in t for t in trazas)


async def test_create_and_rotate_lock_creator_account_and_refuse_inactive(escena):
    """
    Given: un creador con su enlace
    When: lo pide y saca otro; luego su cuenta se desactiva (o se borra) y lo intenta otra vez
    Then: las dos primeras bloquean su cuenta (como el borrado, ADR-059); con la cuenta ya
          no activa, ni lo crea ni saca otro
    """
    from src.modules.user.domain.errors.user_errors import AccountNoLongerActiveError

    torneo = escena.destinos.alta()
    enlace = await escena.mio(torneo)
    await escena.otro(enlace.id)
    assert escena.bloqueadas.count(escena.creador) == 2

    escena.cuenta.is_active = False
    with pytest.raises(AccountNoLongerActiveError):
        await escena.mio(escena.destinos.alta())
    with pytest.raises(AccountNoLongerActiveError):
        await escena.otro(enlace.id)


async def _partida_con_hueco(escena, **mas):
    hueco = uuid4()
    partida = escena.destinos.alta(
        instante=datetime(2026, 12, 20, 9), huecos=[HuecoReservado(hueco, "Juan Pérez")], **mas
    )
    enlace = await escena.mio(partida, kind=QM)
    return partida, enlace, hueco


async def test_claim_slot_enters_it_and_notifies_with_slot_name(escena):
    """
    Given: una partida con el hueco de Juan
    When: Juan lo ocupa con el enlace
    Then: se ocupa ese hueco con el enlace, y el aviso al creador lleva su nombre (H1)
    """
    partida, enlace, hueco = await _partida_con_hueco(escena)
    juan = UserId.generate()

    respuesta = await escena.entrar(enlace.token, juan, hueco)

    assert respuesta.already_in is False
    assert respuesta.target_id == partida
    assert escena.destinos.reclamados == [(QM, partida, juan, enlace.id, hueco)]
    assert escena.destinos.entradas == []
    assert escena.aviso.huecos == ["Juan Pérez"]


async def test_claim_slot_of_finished_match_notifies_creator_and_publishes_after(escena):
    """
    Given: una partida terminada con el hueco de Juan
    When: Juan lo ocupa
    Then: el creador recibe su aviso, que suena como cualquiera (ADR-066), y lo de Juan se
          publica después de guardar (H2)
    """
    partida, enlace, hueco = await _partida_con_hueco(escena, estado=EstadoDeLaEntrada.OPEN)
    escena.destinos.terminada = True

    juan = UserId.generate()

    await escena.entrar(enlace.token, juan, hueco)

    # También suena: el creador puede liberar a un impostor (decisión del dueño)
    assert escena.aviso.huecos == ["Juan Pérez"]
    # Lo suyo se publica después de guardar, aparte
    assert escena.destinos.publicadas == [(QM, partida, juan)]


@pytest.mark.parametrize("motivo", list(MotivoDelHueco))
async def test_claim_taken_slot_or_player_inside_is_not_available(escena, motivo):
    """
    Given: el hueco ya ocupado, o quien lo pide ya juega
    When: intenta ocuparlo
    Then: no disponible con ese motivo, sin aviso (H3)
    """
    _, enlace, hueco = await _partida_con_hueco(escena)
    escena.destinos.hueco_no_disponible = motivo

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, UserId.generate(), hueco)

    assert error.value.reason.value == motivo.value
    assert escena.aviso.avisados == []


async def test_claim_slot_with_tournament_link_is_closed(escena):
    """
    Given: el enlace de un torneo (no tiene huecos)
    When: alguien pide ocupar un hueco con él
    Then: CLOSED, sin tocar el torneo (H4)
    """
    torneo = escena.destinos.alta()
    enlace = await escena.mio(torneo)

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, UserId.generate(), uuid4())

    assert error.value.reason is MotivoNoDisponible.CLOSED
    assert escena.destinos.reclamados == [] and escena.destinos.entradas == []


async def test_claim_slot_twice_is_already_in_without_notice(escena):
    """
    Given: Juan ya ocupó su hueco
    When: lo ocupa otra vez
    Then: `already_in`, sin segundo aviso (H5)
    """
    _, enlace, hueco = await _partida_con_hueco(escena)
    juan = UserId.generate()
    await escena.entrar(enlace.token, juan, hueco)

    respuesta = await escena.entrar(enlace.token, juan, hueco)

    assert respuesta.already_in is True
    assert len(escena.aviso.avisados) == 1


async def test_claim_slot_with_inactive_or_blocking_creator_is_closed(escena):
    """
    Given: el creador desactivado; luego activo pero bloqueado con Juan
    When: Juan intenta ocupar el hueco
    Then: CLOSED las dos veces, sin ocuparlo (H6)
    """
    _, enlace, hueco = await _partida_con_hueco(escena)
    juan = UserId.generate()
    escena.cuenta.is_active = False

    with pytest.raises(InviteLinkNotAvailableError) as inactivo:
        await escena.entrar(enlace.token, juan, hueco)
    escena.cuenta.is_active = True
    escena.bloqueos.parejas.add(frozenset({juan, escena.creador}))
    with pytest.raises(InviteLinkNotAvailableError) as bloqueado:
        await escena.entrar(enlace.token, juan, hueco)

    assert inactivo.value.reason is bloqueado.value.reason is MotivoNoDisponible.CLOSED
    assert escena.destinos.reclamados == []


async def test_preview_lists_reserved_slots_only_when_it_lets_in(escena):
    """
    Given: una partida con el hueco de Juan
    When: se ve el enlace; y con el creador desactivado
    Then: el hueco con su id y su nombre; desactivado, ninguno (P6)
    """
    _, enlace, hueco = await _partida_con_hueco(escena)

    vista = await escena.ver(enlace.token)
    escena.cuenta.is_active = False
    cerrada = await escena.ver(enlace.token)

    assert [(h.participant_id, h.name) for h in vista.reserved_slots] == [(hueco, "Juan Pérez")]
    assert cerrada.state == "CLOSED" and cerrada.reserved_slots == []


async def test_claim_in_play_does_not_publish(escena):
    """
    Given: una partida en juego con el hueco de Juan
    When: Juan lo ocupa
    Then: no se publica nada (no ha terminado); el creador recibe su aviso (H2)
    """
    _, enlace, hueco = await _partida_con_hueco(escena)

    respuesta = await escena.entrar(enlace.token, UserId.generate(), hueco)

    assert respuesta.already_in is False
    assert escena.destinos.publicadas == []
    assert escena.aviso.huecos == ["Juan Pérez"]


async def test_publication_failure_does_not_undo_the_claim_nor_the_notice(escena):
    """
    Given: una partida terminada nueva, con su hueco libre, y Actividad caída al publicar
    When: Bea lo ocupa
    Then: se intentó publicar, falló, y aun así ocupó el hueco y el creador tiene su aviso
    """
    partida, enlace, hueco = await _partida_con_hueco(escena)
    escena.destinos.terminada = True
    escena.destinos.falla_al_publicar = True
    bea = UserId.generate()

    respuesta = await escena.entrar(enlace.token, bea, hueco)

    assert respuesta.already_in is False
    assert escena.destinos.reclamados[-1][2] == bea
    assert escena.destinos.publicadas == [(QM, partida, bea)]
    assert [(link.value, quien) for link, quien in escena.aviso.avisados] == [(enlace.id, bea)]


@pytest.mark.parametrize(
    ("estado", "motivo"),
    [
        (EstadoDeLaEntrada.CLOSED, MotivoNoDisponible.CLOSED),
        (EstadoDeLaEntrada.FULL, MotivoNoDisponible.FULL),
        # No debería llegar nunca; si llega, cerrado (nunca un 500)
        (EstadoDeLaEntrada.OPEN, MotivoNoDisponible.CLOSED),
    ],
)
async def test_target_reasons_are_mapped_explicitly(escena, estado, motivo):
    """
    Given: el destino dice que no con cada estado
    When: alguien entra
    Then: su motivo, con un mapeo explícito; lo que no se espera, CLOSED (no un 500)
    """
    partida = escena.destinos.alta()
    enlace = await escena.mio(partida)
    escena.destinos.no_disponible = estado

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.entrar(enlace.token, UserId.generate())

    assert error.value.reason is motivo


async def test_creator_turns_approval_on_and_off_and_preview_says_so(escena):
    """
    Given: el enlace de un torneo (sin aprobación)
    When: el organizador la enciende, y luego la apaga
    Then: el enlace y su vista previa lo dicen cada vez (AP1)
    """
    enlace = await escena.mio(escena.destinos.alta())

    encendido = await escena.aprobacion(enlace.id, True)
    vista_encendida = await escena.ver(enlace.token)
    apagado = await escena.aprobacion(enlace.id, False)
    vista_apagada = await escena.ver(enlace.token)

    assert enlace.requires_approval is False
    assert (encendido.requires_approval, vista_encendida.requires_approval) == (True, True)
    assert (apagado.requires_approval, vista_apagada.requires_approval) == (False, False)
    assert encendido.token == enlace.token


async def test_approval_by_other_user_on_quick_match_or_revoked_link_is_refused(escena):
    """
    Given: el enlace de un torneo, el de una partida rápida, y uno anulado
    When: otro usuario intenta encenderla; el creador en la partida y en el anulado
    Then: 404; no se puede en una partida; REVOKED en el anulado (AP2)
    """
    torneo = await escena.mio(escena.destinos.alta())
    partida = await escena.mio(escena.destinos.alta(instante=datetime(2026, 12, 20)), kind=QM)
    anulado = await escena.mio(escena.destinos.alta())
    await escena.anular(anulado.id)

    with pytest.raises(InviteLinkNotFoundError):
        await escena.aprobacion(torneo.id, True, quien=UserId.generate())
    with pytest.raises(InviteLinkApprovalNotSupportedError):
        await escena.aprobacion(partida.id, True)
    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.aprobacion(anulado.id, True)

    assert error.value.reason is MotivoNoDisponible.REVOKED
    assert (await escena.ver(partida.token)).requires_approval is False


async def test_rotating_keeps_approval(escena):
    """
    Given: un enlace con la aprobación encendida
    When: el organizador saca otro
    Then: el nuevo la sigue pidiendo (AP3)
    """
    enlace = await escena.mio(escena.destinos.alta())
    await escena.aprobacion(enlace.id, True)

    nuevo = await escena.otro(enlace.id)

    assert nuevo.requires_approval is True
    assert (await escena.ver(nuevo.token)).requires_approval is True


async def test_join_with_approval_asks_the_target_and_skips_the_joined_notice(escena):
    """
    Given: un enlace de torneo con la aprobación encendida, y luego apagada
    When: Juan entra con él; después, Bea
    Then: a Juan se le pide aprobar y queda pendiente, y el organizador recibe el aviso de
          que pide entrar; a Bea no, y su aviso es el de siempre (AP4)
    """
    enlace = await escena.mio(escena.destinos.alta())
    await escena.aprobacion(enlace.id, True)
    juan, bea = UserId.generate(), UserId.generate()

    de_juan = await escena.entrar(enlace.token, juan)
    await escena.aprobacion(enlace.id, False)
    de_bea = await escena.entrar(enlace.token, bea)

    assert escena.destinos.con_aprobacion == [True, False]
    assert (de_juan.pending_approval, de_bea.pending_approval) == (True, False)
    assert [quien for _, quien in escena.aviso.avisados] == [juan, bea]
    assert escena.aviso.pendientes == [True, False]


async def test_new_link_after_revoking_inherits_approval(escena):
    """
    Given: el enlace de un torneo con la aprobación encendida, anulado
    When: el organizador pide su enlace otra vez («obtener o crear»)
    Then: el nuevo la sigue pidiendo, como al sacar otro (AP5)
    """
    torneo = escena.destinos.alta()
    viejo = await escena.mio(torneo)
    await escena.aprobacion(viejo.id, True)
    await escena.anular(viejo.id)
    otro_torneo = await escena.mio(escena.destinos.alta())

    nuevo = await escena.mio(torneo)

    assert nuevo.id != viejo.id
    assert nuevo.requires_approval is True
    assert otro_torneo.requires_approval is False


async def test_new_link_inherits_from_the_last_one_not_an_older_one(escena):
    """
    Given: un enlace con la aprobación encendida; otro sacado de él, apagada y anulado
    When: el organizador pide su enlace otra vez
    Then: apagada: manda el último, no uno anterior (AP5)
    """
    torneo = escena.destinos.alta()
    primero = await escena.mio(torneo)
    await escena.aprobacion(primero.id, True)
    segundo = await escena.otro(primero.id)
    await escena.aprobacion(segundo.id, False)
    await escena.anular(segundo.id)

    nuevo = await escena.mio(torneo)

    assert nuevo.requires_approval is False


async def test_approval_only_in_private_tournaments(escena):
    """
    Given: el enlace de un torneo PÚBLICO
    When: el organizador intenta encenderla; y apagarla
    Then: encender, no se puede (PUBLIC_TOURNAMENT); apagar, sí (AP6)
    """
    enlace = await escena.mio(escena.destinos.alta(aprobacion=False))

    with pytest.raises(InviteLinkApprovalNotSupportedError) as error:
        await escena.aprobacion(enlace.id, True)
    apagada = await escena.aprobacion(enlace.id, False)

    assert error.value.reason == "PUBLIC_TOURNAMENT"
    assert apagada.requires_approval is False


async def test_approval_on_a_tournament_that_became_public_is_ignored(escena):
    """
    Given: un torneo privado con la aprobación encendida que luego pasa a público
    When: se ve el enlace y alguien entra
    Then: la vista previa dice que no se revisa; el destino decide (AP6)
    """
    torneo = escena.destinos.alta()
    enlace = await escena.mio(torneo)
    await escena.aprobacion(enlace.id, True)
    ficha = escena.destinos.fichas[torneo]
    escena.destinos.fichas[torneo] = replace(ficha, approval_allowed=False)

    vista = await escena.ver(enlace.token)

    assert vista.requires_approval is False


async def test_approval_locks_the_account_and_needs_the_target_still_his(escena):
    """
    Given: el enlace de un torneo que ya no es del organizador, y otro suyo
    When: intenta encender la aprobación en cada uno
    Then: en el que ya no es suyo, 404; en el suyo, su cuenta bloqueada primero (AP7)
    """
    ajeno = escena.destinos.alta()
    enlace_ajeno = await escena.mio(ajeno)
    escena.destinos.fichas[ajeno] = replace(
        escena.destinos.fichas[ajeno], creator_id=UserId.generate()
    )
    suyo = await escena.mio(escena.destinos.alta())
    escena.bloqueadas.clear()

    with pytest.raises(InviteLinkNotFoundError):
        await escena.aprobacion(enlace_ajeno.id, True)
    await escena.aprobacion(suyo.id, True)

    assert escena.creador in escena.bloqueadas


async def test_turning_approval_off_approves_the_pending_requests(escena):
    """
    Given: el enlace de un torneo con la aprobación encendida
    When: el organizador la apaga (y antes la había encendido)
    Then: se piden al torneo las solicitudes por el enlace, una vez y al apagar (AP8)
    """
    torneo = escena.destinos.alta()
    enlace = await escena.mio(torneo)

    await escena.aprobacion(enlace.id, True)
    encendida = list(escena.destinos.aprobadas_solas)
    await escena.aprobacion(enlace.id, False)

    assert encendida == []
    assert escena.destinos.aprobadas_solas == [(COMP, torneo, escena.creador, enlace.id)]


async def test_requesting_twice_tells_the_organiser_once(escena):
    """
    Given: un enlace con la aprobación encendida
    When: Juan pide entrar dos veces
    Then: las dos, pendiente y no dentro; al organizador, un aviso: la segunda no cambia
          nada, ni su número (AP9)
    """
    enlace = await escena.mio(escena.destinos.alta())
    await escena.aprobacion(enlace.id, True)
    juan = UserId.generate()

    primera = await escena.entrar(enlace.token, juan)
    segunda = await escena.entrar(enlace.token, juan)

    assert [(r.already_in, r.pending_approval) for r in (primera, segunda)] == [
        (False, True),
        (False, True),
    ]
    assert [quien for _, quien in escena.aviso.avisados] == [juan]


async def test_turning_approval_off_twice_approves_once(escena):
    """
    Given: el enlace de un torneo con la aprobación encendida
    When: el organizador la apaga, y manda «apagada» otra vez
    Then: se piden las solicitudes solo al pasar de encendida a apagada (AP10)
    """
    torneo = escena.destinos.alta()
    enlace = await escena.mio(torneo)
    await escena.aprobacion(enlace.id, False)
    await escena.aprobacion(enlace.id, True)

    await escena.aprobacion(enlace.id, False)
    await escena.aprobacion(enlace.id, False)

    assert escena.destinos.aprobadas_solas == [(COMP, torneo, escena.creador, enlace.id)]


async def test_turning_off_a_revoked_link_approves_its_own_requests(escena):
    """
    Given: un enlace con la aprobación encendida, anulado (ya no deja entrar)
    When: el organizador la apaga en él; y la intenta encender otra vez
    Then: apagarla vale y pide las solicitudes que entraron por ese enlace; encenderla en
          un anulado, REVOKED (AP11)
    """
    torneo = escena.destinos.alta()
    enlace = await escena.mio(torneo)
    await escena.aprobacion(enlace.id, True)
    await escena.anular(enlace.id)

    apagada = await escena.aprobacion(enlace.id, False)
    with pytest.raises(InviteLinkNotAvailableError) as error:
        await escena.aprobacion(enlace.id, True)

    assert apagada.requires_approval is False
    assert escena.destinos.aprobadas_solas == [(COMP, torneo, escena.creador, enlace.id)]
    assert error.value.reason is MotivoNoDisponible.REVOKED


async def test_turning_off_in_a_quick_match_does_nothing(escena):
    """
    Given: el enlace de una partida rápida (nunca pide aprobar)
    When: el creador la apaga
    Then: no es un error: el enlace como estaba, sin pedir nada (AP12)
    """
    partida = await escena.mio(escena.destinos.alta(instante=datetime(2026, 12, 20)), kind=QM)

    apagada = await escena.aprobacion(partida.id, False)

    assert apagada.requires_approval is False
    assert escena.destinos.aprobadas_solas == []


async def test_turning_off_fails_whole_if_approving_them_fails(escena):
    """
    Given: la aprobación encendida; aprobar las solicitudes falla de forma imprevista
    When: el organizador la apaga
    Then: el fallo sube: va en la misma transacción que el cambio, que no se queda a medias
          (en Postgres se deshace; ver la carrera K10) (AP13)
    """
    enlace = await escena.mio(escena.destinos.alta())
    await escena.aprobacion(enlace.id, True)
    escena.destinos.falla_al_aprobar = True

    with pytest.raises(RuntimeError):
        await escena.aprobacion(enlace.id, False)


async def test_turning_off_says_how_many_entered(escena):
    """
    Given: la aprobación encendida; al apagarla entran 2
    When: el organizador la apaga; y la enciende otra vez
    Then: `approved_count` 2; al encenderla, 0 (AP15)
    """
    enlace = await escena.mio(escena.destinos.alta())
    await escena.aprobacion(enlace.id, True)
    escena.destinos.entran_solas = [UserId.generate(), UserId.generate()]

    apagada = await escena.aprobacion(enlace.id, False)
    encendida = await escena.aprobacion(enlace.id, True)

    assert (apagada.approved_count, encendida.approved_count) == (2, 0)


async def test_reading_the_link_kind_takes_no_lock(escena, monkeypatch):
    """
    Given: el enlace de un torneo
    When: el organizador cambia la aprobación
    Then: la fila del enlace se bloquea una sola vez: la lectura del tipo no bloquea (AP16)
    """
    enlace = await escena.mio(escena.destinos.alta())
    bloqueos: list = []
    original = escena.uow.invite_links.find_by_id_for_update

    async def contando(link_id):
        bloqueos.append(link_id)
        return await original(link_id)

    monkeypatch.setattr(escena.uow.invite_links, "find_by_id_for_update", contando)

    await escena.aprobacion(enlace.id, True)

    assert len(bloqueos) == 1


async def test_preview_for_someone_already_invited_does_not_ask_approval(escena):
    """
    Given: un enlace que pide aprobar; Eva ya invitada por el organizador, Juan no
    When: ven la vista previa con su sesión; y un visitante sin ella
    Then: a Eva, que no se revisa (entrará directa); a Juan y al visitante, que sí (AP14)
    """
    torneo = escena.destinos.alta()
    enlace = await escena.mio(torneo)
    await escena.aprobacion(enlace.id, True)
    eva, juan = UserId.generate(), UserId.generate()
    escena.destinos.invitados.add(eva)

    vistas = [await escena.ver(enlace.token, q) for q in (eva, juan, None)]

    assert [v.requires_approval for v in vistas] == [False, True, True]


async def test_turning_off_someone_elses_match_link_is_not_found(escena):
    """
    Given: el enlace de una partida rápida del creador
    When: otro usuario manda «apagada» en él
    Then: 404: aunque en una partida no cambie nada, no se dice nada de un enlace ajeno
          (AP17)
    """
    partida = await escena.mio(escena.destinos.alta(instante=datetime(2026, 12, 20)), kind=QM)

    with pytest.raises(InviteLinkNotFoundError):
        await escena.aprobacion(partida.id, False, quien=UserId.generate())


async def test_rotating_takes_the_time_after_locking_the_target(escena, monkeypatch):
    """
    Given: el enlace de un torneo
    When: se saca otro
    Then: la hora del nuevo se toma con el destino ya bloqueado: su `created_at` sigue el
          orden de los commits y el último hereda bien la aprobación (R8)
    """
    from src.modules.invite_link.application.use_cases import rotate_invite_link_use_case as caso

    enlace = await escena.mio(escena.destinos.alta())
    pasos: list[str] = []
    bloquea = escena.uow.invite_links.lock_target

    async def bloqueado(kind, target_id):
        pasos.append("bloquea")
        return await bloquea(kind, target_id)

    reloj = caso.ahora_utc_sin_zona

    def hora():
        pasos.append("hora")
        return reloj()

    monkeypatch.setattr(escena.uow.invite_links, "lock_target", bloqueado)
    monkeypatch.setattr(caso, "ahora_utc_sin_zona", hora)

    await escena.otro(enlace.id)

    assert pasos == ["bloquea", "hora"]


async def test_who_enters_on_turning_off_replaces_their_notice_silently(escena):
    """
    Given: la aprobación encendida; al apagarla entran Juan y Bea
    When: el organizador la apaga
    Then: a cada uno, «se ha unido» en silencio (sustituye a «pide entrar», sin sonar) (AP18)
    """
    enlace = await escena.mio(escena.destinos.alta())
    await escena.aprobacion(enlace.id, True)
    juan, bea = UserId.generate(), UserId.generate()
    escena.destinos.entran_solas = [juan, bea]

    await escena.aprobacion(enlace.id, False)

    assert [quien for _, quien in escena.aviso.avisados] == [juan, bea]
    assert escena.aviso.silenciosos == [True, True]
    # Con el momento de la admisión: un aviso posterior a ella no se pisa
    (momento,) = set(escena.aviso.admitidos_en)
    assert momento is not None


async def test_a_failing_notice_after_turning_off_does_not_undo_it(escena, caplog):
    """
    Given: al apagar entra Juan; el aviso de Actividad falla
    When: el organizador la apaga
    Then: apagada y Juan dentro (ya guardado); el fallo, en un WARNING (AP19)
    """
    enlace = await escena.mio(escena.destinos.alta())
    await escena.aprobacion(enlace.id, True)
    escena.destinos.entran_solas = [UserId.generate()]
    escena.aviso.falla = True

    with caplog.at_level(logging.WARNING):
        apagada = await escena.aprobacion(enlace.id, False)

    assert (apagada.requires_approval, apagada.approved_count) == (False, 1)
    assert "Could not notify" in caplog.text
