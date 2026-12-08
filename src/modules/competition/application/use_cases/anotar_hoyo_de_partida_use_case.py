"""
Caso de Uso: Anotar un hoyo en una partida de stroke play (#251, PR 5).

Decidido con Agustín (decisión 11 de la #251 y P1-P4, P10, P11 el 9 oct 2026):

- Cada jugador apunta **su golpe** y **el de quien marca**; vale cuando
  coinciden. El cuerpo es el de la Ryder: omitir un campo no es mandarlo nulo
  (#301), y nulo es levantar bola, que en Medal no vale.
- La anotación abre para **toda la franja a su primera salida** (P1), con el
  reloj del servidor a la llegada, nunca uno del cliente (BE #305). Antes,
  `SCORING_NOT_OPEN_YET` con la hora: la cola del móvil lo guarda y reintenta.
- El **primer golpe** pone la partida en juego, y la competición si aún estaba
  cerrada (P2), con las filas bloqueadas: dos primeros golpes a la vez la
  arrancarían dos veces.
- Una tarjeta cerrada (entregada, retirado, no presentado) ya no se toca desde
  aquí: su lado se ignora, como en la Ryder, para que un golpe tardío de la cola
  no la reabra (P3, P10). La corrige el organizador (P9).
- En una partida de uno no hay marcador (P11): su golpe sí, el de un marcado no.
"""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from src.modules.competition.application.dto.scoring_dto import SubmitHoleScoreBodyDTO
from src.modules.competition.application.exceptions import (
    InvalidHoleNumberError,
    NotYourMarkedPlayerError,
    PartidaNotFoundError,
    ScoringNotOpenYetError,
)
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.ports.competition_timezone import ICompetitionTimezone
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.competicion_en_juego import (
    exigir_competicion_en_juego,
)
from src.modules.competition.application.services.jornadas_de_la_competicion import (
    ZonaDesconocidaError,
)
from src.modules.competition.application.services.numero_del_icono import numeros_de
from src.modules.competition.application.services.solicitudes_al_empezar import (
    CerradoAlEmpezar,
    avisar_de_lo_cerrado,
    cerrar_lo_pendiente,
)
from src.modules.competition.application.services.vista_de_la_franja import (
    primera_salida_en_el_campo,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.golpe_de_partida import (
    PRIMER_HOYO,
    ULTIMO_HOYO,
    GolpeDePartida,
)
from src.modules.competition.domain.entities.partida import Partida
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.estado_de_tarjeta import EstadoDeTarjeta
from src.modules.competition.domain.value_objects.estado_partida import EstadoPartida
from src.modules.competition.domain.value_objects.partida_id import PartidaId
from src.modules.competition.domain.value_objects.tournament_type import TournamentType
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_en_utc


class NoEsDeLaPartidaError(Exception):
    """Quien anota no juega esa partida."""

    error_code = "NOT_GROUP_PLAYER"


class SinMarcadorError(Exception):
    """En una partida de uno no hay a quién marcar (P11): lo valida el organizador."""

    error_code = "GROUP_WITHOUT_MARKER"


class PartidaNoAnotableError(Exception):
    """La competición no está cerrada ni en juego: no se anota."""

    error_code = "GROUP_NOT_SCORING"


def comprobar_que_se_juega(competicion: Competition | None) -> Competition:
    """
    Cerrada o en juego: lo único en que se anota o se tocan las tarjetas.

    Raises:
        PartidaNoAnotableError: Si no
    """
    return exigir_competicion_en_juego(
        competicion, lambda _: PartidaNoAnotableError("Esta competición no está en juego.")
    )


async def comprobar_que_abrio(
    uow: CompetitionUnitOfWorkInterface,
    zonas: ICompetitionTimezone,
    partida: Partida,
    llegada: datetime,
) -> None:
    """
    La anotación abre para toda la franja a su primera salida (P1).

    Raises:
        ScoringNotOpenYetError: Antes, con la hora
        PartidaNoAnotableError: Sin zona horaria no se sabe cuándo abre
    """
    franja = await uow.rounds.find_by_id(partida.round_id)
    if franja is None:
        raise PartidaNotFoundError(f"No existe la franja de la partida {partida.id}")
    await comprobar_que_abrio_la_franja(franja, zonas, llegada)


async def comprobar_que_abrio_la_franja(
    franja: Round, zonas: ICompetitionTimezone, llegada: datetime
) -> None:
    """
    Lo mismo, con la franja en la mano.

    Raises:
        ScoringNotOpenYetError: Antes, con la hora
        PartidaNoAnotableError: Sin zona horaria no se sabe cuándo abre
    """
    try:
        # Con el desfase del campo: el error lo lleva al cliente (FE #824)
        abre = await primera_salida_en_el_campo(franja, zonas)
    except ZonaDesconocidaError as e:
        raise PartidaNoAnotableError("El campo de la franja no tiene zona horaria.") from e
    if llegada < abre:
        raise ScoringNotOpenYetError("La anotación de la franja aún no ha abierto", abre)


async def arrancar_la_competicion(
    uow: CompetitionUnitOfWorkInterface, competicion: Competition
) -> CerradoAlEmpezar:
    """
    La competición en juego con su fila bloqueada (como la Ryder, BE #375).

    Devuelve lo que se cerró al empezar (solicitudes pendientes e invitaciones en espera),
    para que quien llama avise en Actividad cuando haya guardado (BE-2, P3).
    """
    bloqueada = comprobar_que_se_juega(await uow.competitions.find_by_id_for_update(competicion.id))
    if bloqueada.status == CompetitionStatus.CLOSED:
        bloqueada.start()
        await uow.competitions.update(bloqueada)
        # Empezar, como iniciarla a mano, cierra lo pendiente
        return await cerrar_lo_pendiente(uow, bloqueada)
    return CerradoAlEmpezar()


class AnotarHoyoDePartidaUseCase:
    """Un jugador apunta su golpe y el de quien marca en un hoyo."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        zonas: ICompetitionTimezone,
        reloj: Callable[[], datetime] = ahora_en_utc,
        actividad: CompetitionActivityPublisherInterface | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._uow = uow
        # El número del icono, en la misma transacción que el cambio (ADR-063)
        self._buzon = buzon
        self._zonas = zonas
        self._reloj = reloj
        # Los avisos de Actividad (BE-2); sin el, no se avisa
        self._actividad = AvisosDeActividad(actividad)

    async def execute(
        self, group_id: UUID, hoyo: int, body: SubmitHoleScoreBodyDTO, quien: UserId
    ) -> None:
        """
        Raises:
            PartidaNotFoundError: Si no existe
            InvalidHoleNumberError: Fuera del 1 al 18
            NoEsDeLaPartidaError: Si quien anota no la juega
            NotYourMarkedPlayerError: Si no es a quien le toca marcar
            SinMarcadorError: Un golpe de marcado en una partida de uno
            PartidaNoAnotableError: Competición ni cerrada ni en juego
            ScoringNotOpenYetError: Antes de la primera salida de la franja
            RayaNoPermitidaError: Levantar bola en Medal
        """
        # El instante en que LLEGA: las consultas no deben abrir lo que aún no abría
        llegada = self._reloj()
        if not PRIMER_HOYO <= hoyo <= ULTIMO_HOYO:
            raise InvalidHoleNumberError(f"Hoyo invalido: {hoyo}")
        cerrado = CerradoAlEmpezar()
        async with self._uow:
            partida = await self._uow.partidas.find_by_id(PartidaId(group_id))
            if partida is None:
                raise PartidaNotFoundError(f"No existe la partida {group_id}")
            marcado = self._comprobar_quien(partida, quien, body)
            competicion = comprobar_que_se_juega(
                await self._uow.competitions.find_by_id(partida.competition_id)
            )
            await comprobar_que_abrio(self._uow, self._zonas, partida, llegada)
            # Una raya en Medal, antes de abrir nada
            acepta_raya = competicion.tournament_type == TournamentType.STABLEFORD
            for campo in ("own_score", "marked_score"):
                if campo in body.model_fields_set:
                    GolpeDePartida.comprobar(getattr(body, campo), acepta_raya)

            # Primero la competición, después la partida: el mismo orden que el
            # resto de lo que toca partidas, y solo en el primer golpe
            if competicion.status == CompetitionStatus.CLOSED:
                cerrado = await arrancar_la_competicion(self._uow, competicion)
            bloqueada = await self._uow.partidas.find_by_id_for_update(partida.id)
            if bloqueada is None:
                raise PartidaNotFoundError(f"No existe la partida {group_id}")
            # Otra vez, ya bloqueada: mientras no sale, el organizador puede mover
            # jugadores o marcadores entre la lectura de arriba y el bloqueo
            marcado = self._comprobar_quien(bloqueada, quien, body)
            if bloqueada.estado == EstadoPartida.SCHEDULED:
                bloqueada.empezar()
                await self._uow.partidas.guardar([bloqueada])

            await self._apuntar(bloqueada, competicion, hoyo, body, quien, marcado, llegada)
            # Lo que cada jugador de la partida tiene por anotar o validar ha cambiado; y si
            # este hoyo la arrancó, lo de toda la competición (ADR-063), una vez
            await self._buzon.encola(numeros_de({*bloqueada.user_ids, *cerrado.numeros}))

        # Si el golpe la arrancó, ya guardado: «tu solicitud se cerró sin plaza» y «no hubo plaza» (P3)
        await avisar_de_lo_cerrado(self._actividad, competicion, cerrado)

    @staticmethod
    def _comprobar_quien(
        partida: Partida, quien: UserId, body: SubmitHoleScoreBodyDTO
    ) -> UserId | None:
        """A quién marca, si manda su golpe; antes de abrir ni guardar nada."""
        if quien not in partida.user_ids:
            raise NoEsDeLaPartidaError("No juegas esta partida.")
        if "marked_score" not in body.model_fields_set:
            return None
        marcado = partida.marcadores.get(quien)
        if marcado is None:
            raise SinMarcadorError("En una partida de uno no hay a quién marcar.")
        if body.marked_player_id != str(marcado.value):
            raise NotYourMarkedPlayerError()
        return marcado

    async def _apuntar(
        self,
        partida: Partida,
        competicion: Competition,
        hoyo: int,
        body: SubmitHoleScoreBodyDTO,
        quien: UserId,
        marcado: UserId | None,
        llegada: datetime,
    ) -> None:
        acepta_raya = competicion.tournament_type == TournamentType.STABLEFORD
        tarjetas = partida.estados_de_tarjeta
        golpes = {
            (g.user_id, g.hoyo): g
            for g in await self._uow.golpes_de_partida.de_la_partida(partida.id)
        }

        def golpe_de(user_id: UserId) -> GolpeDePartida:
            return golpes.get((user_id, hoyo)) or GolpeDePartida.crear(
                partida.id, partida.round_id, partida.competition_id, user_id, hoyo, llegada
            )

        cambiados = []
        if "own_score" in body.model_fields_set and tarjetas[quien] == EstadoDeTarjeta.JUGANDO:
            propio = golpe_de(quien)
            propio.anotar_propio(body.own_score, acepta_raya, quien, llegada)
            cambiados.append(propio)
        if marcado is not None and tarjetas[marcado] == EstadoDeTarjeta.JUGANDO:
            suyo = golpe_de(marcado)
            suyo.anotar_del_marcador(body.marked_score, acepta_raya, quien, llegada)
            cambiados.append(suyo)
        for golpe in cambiados:
            await self._uow.golpes_de_partida.guardar(golpe)
        # Envió desde su pantalla: estuvo en el campo, aunque no se aplicara nada
        # porque esas tarjetas ya estaban cerradas (13 oct 2026)
        if quien not in partida.jugaron:
            partida.marcar_que_jugo(quien)
            await self._uow.partidas.guardar([partida])
