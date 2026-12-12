"""
Casos de Uso: Las partidas de una franja de stroke play (#251, PR 4).

Decidido con Agustín el 6-9 oct 2026:

- Las genera **el organizador** (o un admin), franja a franja, **del cierre de
  inscripciones a la primera salida** y mientras no haya salido ninguna (D11).
- Entran quienes tienen plaza en la franja y la inscripción aprobada.
- Por hándicap fijado, en el orden que elija; a igual hándicap, quien cogió antes
  la plaza; si sobrara uno, la penúltima cede uno (D6).
- Sin zona horaria en el campo no se sabe cuándo sale nadie: no se generan (D10).
- Borrar, con el mismo plazo (D11). Mover, reordenar y cambiar marcadores,
  también con la franja empezada en las partidas que no han salido (#544, 13 oct
  2026), con las reglas de `MovimientosDePartidas` (D13, M1-M3).

Con la competición bloqueada, como las plazas: dos a la vez, una sola.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import NoReturn
from uuid import UUID

from src.modules.competition.application.dto.partidas_dto import (
    GenerateTeeGroupsRequestDTO,
    MyTeeGroupDTO,
    MyTeeGroupsResponseDTO,
    TeeGroupsResponseDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    NotCompetitionCreatorError,
    PartidaNotFoundError,
    PartidasError,
    RoundNotFoundError,
)
from src.modules.competition.application.ports.amigos_interface import AmigosInterface
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.ports.competition_timezone import ICompetitionTimezone
from src.modules.competition.application.ports.eventos_de_amigos_interface import (
    EventosDeAmigosInterface,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.jugadores_de_la_partida import (
    JugadoresDeLaPartida,
)
from src.modules.competition.application.services.lo_jugado_de_una_privada import (
    NoPuedeVerloError,
    con_la_llave,
)
from src.modules.competition.application.services.player_names import PlayerNames
from src.modules.competition.application.services.quien_ve_la_privada import la_ve
from src.modules.competition.application.services.quien_ve_los_inscritos import (
    alcance_de,
    lo_que_ve,
)
from src.modules.competition.application.services.salidas_de_la_franja import (
    las_que_salieron,
    numeros_libres,
)
from src.modules.competition.application.services.salidas_de_la_ronda import de_las_partidas
from src.modules.competition.application.services.vista_de_la_franja import (
    con_plaza_y_aprobados,
    partida_dto,
    primera_salida,
    vista_de_la_franja,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.partida import Partida
from src.modules.competition.domain.entities.plaza_en_franja import PlazaEnFranja
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.policies.marcadores_en_cadena import (
    MarcadoresInvalidosError,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.services.movimientos_de_partidas import (
    MovimientoImposibleError,
    MovimientosDePartidas,
)
from src.modules.competition.domain.services.plazo_de_partidas import (
    PlazoDePartidas,
)
from src.modules.competition.domain.services.reparto_de_partidas import (
    ParaRepartir,
    RepartoDePartidas,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.competition.domain.value_objects.hoja_de_salidas import HojaDeSalidas
from src.modules.competition.domain.value_objects.partida_id import PartidaId
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.competition.domain.value_objects.visibility import Visibility
from src.modules.golf_course.domain.repositories.golf_course_repository import (
    IGolfCourseRepository,
)
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_en_utc

SOLO_EN_FRANJAS = "Solo hay partidas en las franjas de un Stableford o un Medal."


async def _franja_del_organizador(
    uow: CompetitionUnitOfWorkInterface, round_id: RoundId, quien: UserId, is_admin: bool
) -> tuple[Round, Competition, HojaDeSalidas]:
    """La franja, su competición (bloqueada) y su hoja, si quien pide la organiza."""
    franja = await uow.rounds.find_by_id(round_id)
    if franja is None:
        raise RoundNotFoundError(f"No existe la franja {round_id}")
    competicion = await uow.competitions.find_by_id_for_update(franja.competition_id)
    if competicion is None:
        raise CompetitionNotFoundError(f"No existe la competición {franja.competition_id}")
    # Releída con el candado: si a la vez la cambiaron, cuenta como quedó
    franja = await uow.rounds.find_by_id_for_update(round_id)
    if franja is None:
        raise RoundNotFoundError(f"No existe la franja {round_id}")
    if not (is_admin or competicion.is_creator(quien)):
        raise NotCompetitionCreatorError("Solo el organizador hace las partidas")
    if franja.hoja_de_salidas is None:
        raise PartidasError(SOLO_EN_FRANJAS)
    return franja, competicion, franja.hoja_de_salidas


@dataclass
class _Abierta:
    """La franja, su competición bloqueada, sus partidas y el momento, dentro de plazo."""

    franja: Round
    competicion: Competition
    hoja: HojaDeSalidas
    partidas: list[Partida]
    ahora: datetime
    # Las que ya salieron: su hora llegó o tienen golpes (#544)
    salidas: frozenset[PartidaId] = frozenset()
    # Con la franja empezada, las salidas libres aún por llegar; None si no (#544)
    libres: list[int] | None = None


class _ConLaFranja:
    """Lo común: el organizador, dentro de plazo, y la vista al terminar."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        zonas: ICompetitionTimezone,
        user_repository: UserRepositoryInterface,
        reloj: Callable[[], datetime] = ahora_en_utc,
        actividad: CompetitionActivityPublisherInterface | None = None,
    ):
        """
        Args:
            actividad: Los avisos de salida en Actividad (G); sin el, no se avisa
        """
        self._uow = uow
        self._zonas = zonas
        self._usuarios = user_repository
        self._reloj = reloj
        self._actividad = AvisosDeActividad(actividad)

    async def _abrir(self, round_id: RoundId, quien: UserId, is_admin: bool) -> _Abierta:
        """
        Raises:
            RoundNotFoundError, CompetitionNotFoundError, NotCompetitionCreatorError,
            PartidasError, ZonaDesconocidaError, PlazoCerradoError, PartidaEmpezadaError
        """
        franja, competicion, hoja = await _franja_del_organizador(
            self._uow, round_id, quien, is_admin
        )
        ahora = self._reloj()
        partidas = await self._uow.partidas.de_la_franja(franja.id)
        PlazoDePartidas.comprobar(
            competicion.status, await primera_salida(franja, self._zonas), ahora, partidas
        )
        return _Abierta(franja, competicion, hoja, partidas, ahora)

    async def _abrir_para_tocar(
        self,
        round_id: RoundId,
        quien: UserId,
        is_admin: bool,
        solo: PartidaId | None = None,
    ) -> _Abierta:
        """
        Para mover, reordenar o cambiar marcadores: también con la franja empezada,
        en las partidas que no han salido (#544). Cada caso dice cuáles toca.

        Args:
            solo: La única que se va a tocar (marcadores): solo se bloquea esa

        Raises:
            RoundNotFoundError, CompetitionNotFoundError, NotCompetitionCreatorError,
            PartidasError, ZonaDesconocidaError, PlazoCerradoError
        """
        franja, competicion, hoja = await _franja_del_organizador(
            self._uow, round_id, quien, is_admin
        )
        ahora = self._reloj()
        PlazoDePartidas.comprobar_estado(competicion.status)
        # Sin zona no se sabe qué ha salido: se rechaza, como antes (/code-review)
        empezada = ahora >= await primera_salida(franja, self._zonas)
        # Bloqueadas antes de decidir, por número: anotar el primer golpe ya puede
        # coincidir con mover, y sin esto se pisaría (revisor). El mismo orden que
        # cerrar la franja: competición, franja y partidas
        partidas = []
        for p in sorted(await self._uow.partidas.de_la_franja(franja.id), key=lambda p: p.numero):
            if solo is not None and p.id != solo:
                partidas.append(p)
            elif bloqueada := await self._uow.partidas.find_by_id_for_update(p.id):
                partidas.append(bloqueada)
        salidas = await las_que_salieron(franja, partidas, self._zonas, ahora)
        libres = await numeros_libres(franja, partidas, self._zonas, ahora) if empezada else None
        return _Abierta(franja, competicion, hoja, partidas, ahora, frozenset(salidas), libres)

    async def _vista(
        self, abierta: _Abierta, partidas: list[Partida], plazas: list[PlazaEnFranja] | None = None
    ) -> TeeGroupsResponseDTO:
        return await vista_de_la_franja(
            self._uow,
            abierta.competicion,
            abierta.franja,
            partidas,
            self._zonas,
            self._usuarios,
            abierta.ahora,
            plazas,
        )


class GenerarPartidasUseCase(_ConLaFranja):
    """El organizador reparte una franja en partidas (y reemplaza las que hubiera)."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        jugadores: JugadoresDeLaPartida,
        zonas: ICompetitionTimezone,
        user_repository: UserRepositoryInterface,
        reloj: Callable[[], datetime] = ahora_en_utc,
        actividad: CompetitionActivityPublisherInterface | None = None,
    ):
        super().__init__(uow, zonas, user_repository, reloj, actividad)
        self._jugadores = jugadores

    async def execute(
        self,
        round_id: UUID,
        request: GenerateTeeGroupsRequestDTO,
        quien: UserId,
        is_admin: bool,
    ) -> TeeGroupsResponseDTO:
        """
        Raises:
            Los de `_abrir`, y además:
            RepartoImposibleError: Con un solo jugador
            JugadoresSinHandicapError, JugadoresSinBarraError: Con todos los afectados
        """
        async with self._uow:
            abierta = await self._abrir(RoundId(round_id), quien, is_admin)
            antes = de_las_partidas(abierta.franja, abierta.partidas)
            plazas = await con_plaza_y_aprobados(self._uow, abierta.franja)
            fotos = await self._jugadores.construir(
                self._uow, abierta.competicion, abierta.franja, [p.user_id for p in plazas]
            )
            grupos = RepartoDePartidas.repartir(
                [ParaRepartir(p.user_id, fotos[p.user_id].handicap, p.creada) for p in plazas],
                abierta.hoja.jugadores_por_partida,
                request.order,
            )
            partidas = [
                Partida.crear(
                    abierta.competicion.id, abierta.franja.id, numero, [fotos[u] for u in grupo]
                )
                for numero, grupo in enumerate(grupos, start=1)
            ]
            await self._uow.partidas.reemplazar_franja(abierta.franja.id, partidas)
            vista = await self._vista(abierta, partidas)
            despues = de_las_partidas(abierta.franja, partidas)
        # Regenerar con los mismos grupos no avisa a nadie (G3)
        await self._actividad.salidas_cambiadas(
            abierta.competicion, abierta.franja.id, antes, despues
        )
        return vista


class MoverJugadorUseCase(_ConLaFranja):
    """El organizador mueve a un jugador a otra partida, intercambiando o a una nueva."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        jugadores: JugadoresDeLaPartida,
        zonas: ICompetitionTimezone,
        user_repository: UserRepositoryInterface,
        reloj: Callable[[], datetime] = ahora_en_utc,
        actividad: CompetitionActivityPublisherInterface | None = None,
    ):
        super().__init__(uow, zonas, user_repository, reloj, actividad)
        self._jugadores = jugadores

    async def execute(
        self,
        round_id: UUID,
        user_id: UUID,
        group_id: UUID | None,
        swap_with_user_id: UUID | None,
        quien: UserId,
        is_admin: bool,
    ) -> TeeGroupsResponseDTO:
        """
        Args:
            group_id: La partida de destino; None, una nueva (M1): al final, o con la
                franja empezada en la primera salida libre aún por llegar (#544)
            swap_with_user_id: Con quién de la de destino se intercambia

        Raises:
            Los de `_abrir_para_tocar`, y además:
            MovimientoImposibleError: Con la clave del motivo
            PartidaYaSalidaError: Desde o hacia una que ya salió
        """
        async with self._uow:
            abierta = await self._abrir_para_tocar(RoundId(round_id), quien, is_admin)
            # Antes de mover: mover cambia las partidas en su sitio
            antes = de_las_partidas(abierta.franja, abierta.partidas)
            jugador = UserId(user_id)
            plazas = await con_plaza_y_aprobados(self._uow, abierta.franja)
            if jugador not in {p.user_id for p in plazas}:
                raise MovimientoImposibleError(
                    "PLAYER_NOT_IN_WINDOW", "Ese jugador no tiene plaza en esta franja."
                )
            foto = next(
                (j for p in abierta.partidas for j in p.jugadores if j.user_id == jugador), None
            )
            if foto is None:
                # Sin partida (cambió de franja, o cogió plaza después): su foto, de ahora
                fotos = await self._jugadores.construir(
                    self._uow, abierta.competicion, abierta.franja, [jugador]
                )
                foto = fotos[jugador]
            cambios = MovimientosDePartidas.mover(
                abierta.partidas,
                foto,
                PartidaId(group_id) if group_id else None,
                UserId(swap_with_user_id) if swap_with_user_id else None,
                abierta.hoja,
                abierta.competicion.id,
                abierta.franja.id,
                abierta.salidas,
                abierta.libres,
            )
            await self._uow.partidas.borrar(cambios.borrar)
            await self._uow.partidas.guardar(cambios.guardar)
            await self._uow.partidas.anadir(cambios.crear)
            quedan = [p for p in abierta.partidas if p not in cambios.borrar] + cambios.crear
            vista = await self._vista(abierta, quedan, plazas)
            despues = de_las_partidas(abierta.franja, quedan)
        # Solo a quien le cambia algo: los de las partidas tocadas y los que suben (G3)
        await self._actividad.salidas_cambiadas(
            abierta.competicion, abierta.franja.id, antes, despues
        )
        return vista


class ReordenarPartidasUseCase(_ConLaFranja):
    """El organizador cambia el orden de salida de las partidas."""

    async def execute(
        self, round_id: UUID, group_ids: list[UUID], quien: UserId, is_admin: bool
    ) -> TeeGroupsResponseDTO:
        """
        Raises:
            Los de `_abrir_para_tocar`, y además:
            MovimientoImposibleError: INVALID_GROUP_ORDER, si no van todas una vez
            PartidaYaSalidaError: Si cambia de sitio una que ya salió
        """
        async with self._uow:
            abierta = await self._abrir_para_tocar(RoundId(round_id), quien, is_admin)
            antes = de_las_partidas(abierta.franja, abierta.partidas)
            cambiadas = MovimientosDePartidas.reordenar(
                abierta.partidas, [PartidaId(g) for g in group_ids], abierta.salidas
            )
            await self._uow.partidas.guardar(cambiadas)
            vista = await self._vista(abierta, abierta.partidas)
            despues = de_las_partidas(abierta.franja, abierta.partidas)
        # Solo a quien le cambia la hora (G3)
        await self._actividad.salidas_cambiadas(
            abierta.competicion, abierta.franja.id, antes, despues
        )
        return vista


class CambiarMarcadoresUseCase(_ConLaFranja):
    """El organizador cambia quién marca a quién en una partida (D12)."""

    async def execute(
        self,
        group_id: UUID,
        markers: list[tuple[UUID, UUID]],
        quien: UserId,
        is_admin: bool,
    ) -> TeeGroupsResponseDTO:
        """
        Args:
            markers: (marcador, marcado), uno por cada jugador de la partida

        Raises:
            PartidaNotFoundError: Si no existe
            Los de `_abrir_para_tocar`, y además:
            MarcadoresInvalidosError: Si alguien se marca a sí mismo, o no es biyección
            PartidaYaSalidaError: Si esa partida ya salió (#544)
        """
        async with self._uow:
            encontrada = await self._uow.partidas.find_by_id(PartidaId(group_id))
            if encontrada is None:
                raise PartidaNotFoundError(f"No existe la partida {group_id}")
            abierta = await self._abrir_para_tocar(
                encontrada.round_id, quien, is_admin, solo=encontrada.id
            )
            # Releída con el candado: si otra petición la borró mientras, no existe
            partida = next((p for p in abierta.partidas if p.id == encontrada.id), None)
            if partida is None:
                raise PartidaNotFoundError(f"No existe la partida {group_id}")
            PlazoDePartidas.comprobar_que_se_pueden_tocar(
                abierta.competicion.status, [partida], abierta.salidas
            )
            marcadores = {UserId(a): UserId(b) for a, b in markers}
            if len(marcadores) != len(markers):
                raise MarcadoresInvalidosError("Cada jugador marca a uno solo.")
            partida.cambiar_marcadores(marcadores)
            await self._uow.partidas.guardar([partida])
            vista = await self._vista(abierta, abierta.partidas)
        return vista


class BorrarPartidasUseCase(_ConLaFranja):
    """El organizador borra las partidas de una franja, para empezar de cero (D9)."""

    async def execute(self, round_id: UUID, quien: UserId, is_admin: bool) -> None:
        """
        Raises:
            Los de `_abrir`
        """
        async with self._uow:
            abierta = await self._abrir(RoundId(round_id), quien, is_admin)
            antes = de_las_partidas(abierta.franja, abierta.partidas)
            await self._uow.partidas.borrar(abierta.partidas)
        # Sin partidas no hay salida: se retiran los avisos de la franja (G4)
        await self._actividad.salidas_cambiadas(abierta.competicion, abierta.franja.id, antes, {})


class VerPartidasUseCase:
    """
    Las partidas de una franja: cualquiera con sesión las ve, como la Ryder (D8);
    en una privada, solo quien está dentro (con la llave, la de su amigo: 27 oct).

    Los que aún no tienen partida, en cambio, son inscritos sin publicar: de
    ellos cada uno ve a quien le deja `quien_ve_los_inscritos` (release social 2).
    """

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        zonas: ICompetitionTimezone,
        user_repository: UserRepositoryInterface,
        reloj: Callable[[], datetime] = ahora_en_utc,
        amigos: AmigosInterface | None = None,
        eventos: EventosDeAmigosInterface | None = None,
    ):
        self._uow = uow
        self._zonas = zonas
        self._usuarios = user_repository
        self._reloj = reloj
        self._amigos = amigos
        # La llave de quien está fuera de una privada (27 oct 2026)
        self._eventos = eventos

    async def execute(
        self, round_id: UUID, quien: UserId, is_admin: bool, *, email: str | None = None
    ) -> TeeGroupsResponseDTO:
        """
        `editable` solo para quien puede editar: el organizador o un admin (#541).

        Raises:
            RoundNotFoundError, CompetitionNotFoundError: Si no existen
            NoPuedeVerloError: Si no es una franja, de una privada que no ve (lo jugado)
            PartidasError: Si no es una franja de stroke play
        """
        async with self._uow:
            franja = await self._uow.rounds.find_by_id(RoundId(round_id))
            if franja is None:
                raise RoundNotFoundError(f"No existe la franja {round_id}")
            competicion = await self._uow.competitions.find_by_id(franja.competition_id)
            if competicion is None:
                raise CompetitionNotFoundError(f"No existe la competición {franja.competition_id}")
            # Una sesión que no es franja: quién la ve se decide en la misma transacción, y
            # la llave de lo jugado después, fuera (2.ª pasada del Kind)
            no_es_franja = franja.hoja_de_salidas is None
            if no_es_franja:
                la_ve_ya = await la_ve(
                    self._uow, competicion, quien, es_admin=is_admin, email=email
                )
            else:
                partidas = await self._uow.partidas.de_la_franja(franja.id)
                # Una lectura de los aprobados para la vista y para la regla (PR 2)
                aprobados = await self._uow.enrollments.find_by_competition_and_status(
                    competicion.id, EnrollmentStatus.APPROVED
                )
                vista = await vista_de_la_franja(
                    self._uow,
                    competicion,
                    franja,
                    partidas,
                    self._zonas,
                    self._usuarios,
                    self._reloj(),
                    plazas=await con_plaza_y_aprobados(self._uow, franja, aprobados),
                )
                if is_admin or competicion.is_creator(quien):
                    return vista
                alcance = await alcance_de(
                    self._uow, competicion, quien, email=email, aprobados=aprobados
                )
        if no_es_franja:
            await self._no_es_una_franja(competicion.id, quien, la_ve_ya)
        ve = await lo_que_ve(alcance, quien, self._amigos)
        # En una privada, sus partidas solo las ve quien está dentro; de fuera,
        # con la llave, la de su amigo (27 oct 2026)
        jugado = await con_la_llave(
            competicion.visibility is not Visibility.PRIVATE or ve.completa,
            competicion.id,
            quien,
            self._eventos,
        )
        # Nada es «puedes editar» para quien no organiza (#541, #544)
        return vista.model_copy(
            update={
                "editable": False,
                "can_add_group": False,
                "groups": [
                    g.model_copy(update={"can_change": False})
                    for g in vista.groups
                    if jugado.ve_la_partida(UserId(str(p.user_id)) for p in g.players)
                ],
                "unassigned_players": [
                    p for p in vista.unassigned_players if ve.ve_a(UserId(p.user_id))
                ],
            }
        )

    async def _no_es_una_franja(
        self, competition_id: CompetitionId, quien: UserId, dentro: bool
    ) -> NoReturn:
        """
        Una sesión de Ryder no tiene partidas de franja: 400 `NOT_A_TEE_WINDOW`. Pero de una
        privada que no ve (ni por la regla de la ficha, `la_ve`, que también deja a quien
        tiene una invitación viva, ni con la llave de su Actividad), antes el 403 de lo
        jugado, como sus hermanas: el 400 diría que existe y que es una Ryder (2.ª pasada del
        Kind). Una franja de stroke play de una privada, en cambio, responde 200 con lo que ve
        (vacío, de fuera y sin llave): se deja así a propósito.

        Raises:
            NoPuedeVerloError: Si no está dentro ni tiene la llave
            PartidasError: Si no es una franja
        """
        if not (
            await con_la_llave(dentro, competition_id, quien, self._eventos)
        ).ve_la_clasificacion:
            raise NoPuedeVerloError
        raise PartidasError(SOLO_EN_FRANJAS)


class MisPartidasUseCase:
    """Las partidas de quien pregunta en una competición, por día y hora de salida."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        user_repository: UserRepositoryInterface,
        golf_courses: IGolfCourseRepository | None = None,
    ):
        self._uow = uow
        self._usuarios = user_repository
        # Para el nombre del campo de cada franja («Mis Próximos Partidos», BE #532)
        self._campos = golf_courses

    async def execute(self, competition_id: UUID, quien: UserId) -> MyTeeGroupsResponseDTO:
        """
        Args:
            competition_id: La competición
            quien: Quien pregunta: sus partidas, con sus compañeros

        Returns:
            Sus partidas por día y hora de salida; vacío si no juega ninguna
        """
        async with self._uow:
            competicion_id = CompetitionId(competition_id)
            partidas = await self._uow.partidas.del_jugador(competicion_id, quien)
            franjas: dict[RoundId, tuple[Round, HojaDeSalidas]] = {}
            for partida in partidas:
                if partida.round_id not in franjas:
                    franja = await self._uow.rounds.find_by_id(partida.round_id)
                    if franja is not None and franja.hoja_de_salidas is not None:
                        franjas[partida.round_id] = (franja, franja.hoja_de_salidas)
            nombres = await PlayerNames.de_la_competicion(
                list({u for p in partidas for u in p.user_ids}),
                competicion_id,
                self._usuarios,
                self._uow,
            )
            campos = (
                await self._campos.find_names_by_ids(
                    list({franja.golf_course_id for franja, _ in franjas.values()})
                )
                if self._campos and franjas
                else {}
            )
            mias = []
            for partida in partidas:
                if partida.round_id not in franjas:
                    continue
                franja, hoja = franjas[partida.round_id]
                mias.append(
                    (
                        (franja.round_date, hoja.hora_de(partida.numero)),
                        MyTeeGroupDTO(
                            round_id=franja.id.value,
                            round_date=franja.round_date,
                            session_type=franja.session_type.value,
                            golf_course_id=franja.golf_course_id.value,
                            golf_course_name=campos.get(str(franja.golf_course_id)),
                            group=partida_dto(partida, hoja, nombres),
                        ),
                    )
                )
        return MyTeeGroupsResponseDTO(groups=[dto for _, dto in sorted(mias, key=lambda m: m[0])])
