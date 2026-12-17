"""
Adaptador: la tarjeta y la clasificación de una partida rápida, vistas desde compartir
(ADR-068).

Con la vista de solo lectura de quick_match y quien comparte como quien mira (participante,
o amigo con la partida terminada: sus reglas y sus nombres, tal cual). Los golpes que recibe
cada uno son los de la propia partida; el par, el de su barra. Una raya (hoyo anotado sin
número) vale cero puntos y su doble bogey neto. En foursomes la bola es del bando, a nombre de
su primer jugador: la tarjeta es la de la pareja, sin puntos.

La clasificación y el resultado del match play, solo terminada y con EL MISMO cálculo que lo
que se publica en Actividad (`clasificacion_de_la_partida_rapida` de social): quién cuenta,
el puesto, el desempate por el índice con el que jugó cada uno y el tanteo («3&2»). De la
vista solo salen los nombres, como los ve quien comparte.
"""

from uuid import UUID

from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.dto.quick_match_dto import (
    SharedQuickMatchDetailResponseDTO,
    SharedQuickMatchParticipantDTO,
)
from src.modules.quick_match.application.exceptions import (
    QuickMatchNotFoundError,
    QuickMatchNotSharedError,
)
from src.modules.quick_match.application.services.course_context import course_context_for
from src.modules.quick_match.application.use_cases.get_shared_quick_match_use_case import (
    GetSharedQuickMatchUseCase,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.services.stroke_allocation_service import (
    StrokeAllocationService,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.share.application.exceptions import (
    MotivoNoDisponible,
    ShareNotAvailableError,
    ShareTargetNotFoundError,
)
from src.modules.share.application.ports.lectura_port import (
    ClasificacionLeida,
    FilaLeida,
    ILectorDeLoCompartido,
    TablaLeida,
)
from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    HoyoDeLaTarjeta,
    PartidoRyder,
    TarjetaDelJugador,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
from src.modules.share.infrastructure.adapters.tarjetas_de_competition_adapter import subtitulo
from src.modules.social.application.clasificacion_de_la_partida_rapida import (
    Lectura,
    clasificacion,
    lectura_de,
    match_play,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.match_play_scoring import MatchPlayScoring
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat

_HOYOS = 18
# Quien mira no puede ver ese nombre (un bloqueo, una cuenta desactivada)
SIN_NOMBRE = "Jugador"


class ComoAcaboLaPartidaRapida:
    """Lee lo que necesita el cálculo compartido con Actividad, en su propia transacción."""

    def __init__(
        self,
        partidas: QuickMatchUnitOfWorkInterface,
        campos: GolfCourseUnitOfWorkInterface,
        usuarios: UserUnitOfWorkInterface,
    ):
        self._partidas = partidas
        self._campos = campos
        self._usuarios = usuarios

    async def de(self, quick_match_id: UUID) -> Lectura | None:
        """La lectura de una partida terminada; None si no existe o no está terminada."""
        async with self._partidas, self._campos, self._usuarios:
            partida = await self._partidas.quick_matches.find_by_id(QuickMatchId(quick_match_id))
            if partida is None or partida.status != QuickMatchStatus.COMPLETED:
                return None
            return await lectura_de(
                partida, self._partidas, self._campos, self._usuarios, StrokeAllocationService()
            )


class LectorDePartidaRapidaAdapter(ILectorDeLoCompartido):
    """La tarjeta de un participante y la clasificación de la partida."""

    def __init__(
        self,
        compartida: GetSharedQuickMatchUseCase,
        campos: GolfCourseUnitOfWorkInterface,
        como_acabo: ComoAcaboLaPartidaRapida,
    ):
        self._compartida = compartida
        self._campos = campos
        self._como_acabo = como_acabo

    async def lee(
        self,
        scope: ShareScope,
        target_id: UUID,
        quien: UserId,
        es_admin: bool,
        *,
        kind: ShareKind,
        subject_id: UUID | None = None,
    ) -> ClasificacionLeida:
        try:
            vista = await self._compartida.execute(str(target_id), str(quien.value))
        except (QuickMatchNotFoundError, QuickMatchNotSharedError) as error:
            raise ShareTargetNotFoundError("Share target not found") from error
        if vista.status == QuickMatchStatus.CANCELLED.value:
            raise ShareTargetNotFoundError("Cancelled")
        async with self._campos:
            campo = await self._campos.golf_courses.find_by_id(GolfCourseId(vista.golf_course_id))
        if campo is None:
            raise ShareTargetNotFoundError("Golf course not found")
        contexto = course_context_for(campo)
        nombre_del_campo = str(campo.name)
        # Sin nombre propio, la partida se llama como su campo
        titulo = vista.name or nombre_del_campo
        if kind is ShareKind.SCORECARD:
            return self._de_un_participante(vista, contexto, subject_id, titulo, nombre_del_campo)
        if vista.status != QuickMatchStatus.COMPLETED.value:
            raise ShareNotAvailableError(MotivoNoDisponible.NOT_FINISHED)
        lectura = await self._como_acabo.de(target_id)
        if lectura is None:
            raise ShareTargetNotFoundError("Share target not found")
        if vista.match_format:
            return self._match_play(vista, lectura, titulo, nombre_del_campo)
        return self._clasificacion(vista, lectura, titulo, nombre_del_campo)

    def _de_un_participante(
        self, vista, contexto, subject_id, titulo: str, campo: str
    ) -> ClasificacionLeida:
        jugador = next((p for p in vista.participants if p.participant_id == subject_id), None)
        # La tarjeta de quien no puede ver (un bloqueo, una cuenta desactivada, el invitado
        # de la partida de un amigo): el mismo 404 que si no estuviera
        if jugador is None or not _visible(jugador):
            raise ShareTargetNotFoundError("Participant not in the match")
        foursomes = vista.match_format == MatchFormat.FOURSOMES.value
        bando = (
            [p for p in vista.participants if p.team == jugador.team] if foursomes else [jugador]
        )
        # La tarjeta de una pareja con alguien que no ve: el mismo 404 que la de él
        if not all(_visible(p) for p in bando):
            raise ShareTargetNotFoundError("Participant not in the match")
        tarjeta = _tarjeta(vista, bando[0], bando, contexto)
        return ClasificacionLeida(
            titulo=titulo,
            subtitulo=subtitulo(campo, tarjeta.hoyos),
            # El día, en la zona de quien comparte
            dia=None,
            jugada_en=vista.played_at,
            estado=_estado(vista.status),
            contenido=tarjeta,
            player_ids=tuple(p.user_id for p in bando),
        )

    @staticmethod
    def _clasificacion(vista, lectura: Lectura, titulo: str, campo: str) -> ClasificacionLeida:
        calculada = clasificacion(lectura)
        # Nadie llega a los nueve hoyos (o a los de la referencia): no hay vuelta que cuente
        if not calculada.cuentan:
            raise ShareNotAvailableError(MotivoNoDisponible.NO_SCORES)
        por_id = {p.participant_id: p for p in vista.participants}
        golpes = {s.participant_id: s.playing_handicap for s in vista.participant_strokes}
        medal = calculada.es_medal
        filas = []
        for vuelta in calculada.vueltas:
            pid = vuelta.participant.participant_id.value
            puesto = calculada.puestos.get(vuelta.participant.participant_id)
            # Uno solo que cuenta es como quien juega solo: sin puesto (lo de Actividad)
            if not calculada.hay_puesto:
                puesto = None
            filas.append(
                FilaLeida(
                    user_id=por_id[pid].user_id if pid in por_id else None,
                    puesto=puesto.position if puesto else None,
                    empatado=puesto.tied if puesto else False,
                    nombre=_nombre(por_id[pid]) if pid in por_id else SIN_NOMBRE,
                    valor=vuelta.to_par if medal else vuelta.points,
                    golpes_brutos=vuelta.gross,
                    golpes_netos=vuelta.net,
                    # De quien no puede ver, ni el nombre ni su hándicap de juego
                    hcp=golpes.get(pid) if pid in por_id and _visible(por_id[pid]) else None,
                )
            )
        filas.sort(key=lambda f: (f.puesto is None, f.puesto or 0))
        tipo = TipoDeTabla.MEDAL if medal else TipoDeTabla.STABLEFORD
        return ClasificacionLeida(
            titulo=titulo,
            # Sin nombre propio el título ya es el campo: no se repite
            subtitulo=campo if campo != titulo else None,
            dia=None,
            jugada_en=vista.played_at,
            estado=EstadoDelJuego.FINAL,
            contenido=TablaLeida(tipo, tuple(filas)),
            player_ids=(),
        )

    @staticmethod
    def _match_play(vista, lectura: Lectura, titulo: str, campo: str) -> ClasificacionLeida:
        calculado = match_play(lectura, MatchPlayScoring())
        # Sin hoyos que adjudicar o sin terminar (lo que Actividad cuenta como sin terminar)
        if calculado is None or not calculado.cuenta or calculado.resultado.score is None:
            raise ShareNotAvailableError(MotivoNoDisponible.NO_RESULT)
        por_id = {p.participant_id: p for p in vista.participants}
        lado_a = [por_id[p.value] for p in calculado.bando_a if p.value in por_id]
        lado_b = [por_id[p.value] for p in calculado.bando_b if p.value in por_id]
        return ClasificacionLeida(
            titulo=titulo,
            # Sin nombre propio el título ya es el campo: no se repite
            subtitulo=campo if campo != titulo else None,
            dia=None,
            jugada_en=vista.played_at,
            estado=EstadoDelJuego.FINAL,
            contenido=PartidoRyder(
                formato=vista.match_format,
                equipo_a="",
                equipo_b="",
                jugadores_a=tuple(_nombre(p) for p in lado_a),
                jugadores_b=tuple(_nombre(p) for p in lado_b),
                # «3&2» si se decidió antes del 18; «2UP» o «AS» si no
                resultado=calculado.resultado.score,
                ganador=calculado.resultado.winner,
                hoyos=None,
            ),
            player_ids=tuple(p.user_id for p in (*lado_a, *lado_b)),
        )


def _estado(status: str) -> EstadoDelJuego | None:
    if status == QuickMatchStatus.PENDING.value:
        return None
    if status == QuickMatchStatus.IN_PROGRESS.value:
        return EstadoDelJuego.LIVE
    return EstadoDelJuego.FINAL


def _visible(p: SharedQuickMatchParticipantDTO) -> bool:
    """Si quien mira puede ver su nombre (la vista se lo quita si no)."""
    return bool(p.name or p.first_name or p.last_name)


def _nombre(p: SharedQuickMatchParticipantDTO) -> str:
    if p.name:
        return p.name
    partes = [x for x in (p.first_name, p.last_name) if x]
    return " ".join(partes) if partes else SIN_NOMBRE


def _tarjeta(
    vista: SharedQuickMatchDetailResponseDTO,
    dueno: SharedQuickMatchParticipantDTO,
    bando: list,
    contexto,
) -> TarjetaDelJugador:
    """La tarjeta con la bola de `dueno` (en foursomes, la del bando) y los nombres del bando."""
    barra = TeeColor(dueno.tee_color) if dueno.tee_color else None
    genero = Gender(dueno.tee_gender) if dueno.tee_gender else None
    pares = contexto.pars_for(barra, genero)
    golpes = next(
        (s for s in vista.participant_strokes if s.participant_id == dueno.participant_id), None
    )
    recibidos = golpes.strokes_by_hole if golpes else {}
    anotados = {
        s.hole_number: s.score
        for s in vista.hole_scores
        if s.participant_id == dueno.participant_id
    }
    hoyos = tuple(
        HoyoDeLaTarjeta.de(
            n,
            pares.get(n, 4),
            anotados.get(n),
            n in anotados and anotados[n] is None,
            recibidos.get(n, 0),
        )
        for n in range(1, _HOYOS + 1)
    )
    return TarjetaDelJugador(
        nombres=tuple(_nombre(p) for p in bando),
        hcp_de_juego=golpes.playing_handicap if golpes else None,
        # DECISIÓN (ADR-068): en foursomes la tarjeta es de la pareja, sin puntos
        con_puntos=vista.match_format != MatchFormat.FOURSOMES.value,
        hoyos=hoyos,
    )
