"""
Adaptador: la tarjeta y la clasificación de una partida rápida, vistas desde compartir
(ADR-068).

Con la vista de solo lectura de quick_match y quien comparte como quien mira (participante,
o amigo con la partida terminada: sus reglas y sus nombres, tal cual). Los golpes que recibe
cada uno son los de la propia partida; el par, el de su barra. Una raya (hoyo anotado sin
número) vale cero puntos y su doble bogey neto. En foursomes la bola es del bando, a nombre de
su primer jugador: la tarjeta es la de la pareja, sin puntos.

La clasificación, solo terminada: en Stableford por puntos, en Medal por el neto respecto al
par, con el desempate de siempre (menos hándicap delante, `rank`); puesto para quienes tienen
todos los hoyos de la partida, y al menos nueve. Un match play, sus jugadores y su resultado.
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
from src.modules.share.application.exceptions import (
    MotivoNoDisponible,
    ShareNotAvailableError,
    ShareTargetNotFoundError,
)
from src.modules.share.application.ports.lectura_port import (
    ClasificacionLeida,
    FilaLeida,
    ILectorDeClasificaciones,
    TablaLeida,
)
from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    PartidoRyder,
    TarjetaDelJugador,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
from src.modules.share.infrastructure.adapters.tarjetas_de_competition_adapter import (
    hoyo,
    subtitulo,
)
from src.modules.social.domain.services.ranking import rank
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.gender import Gender

_HOYOS = 18
_FOURSOMES = "FOURSOMES"
_PENDIENTE, _EN_JUEGO, _TERMINADA, _CANCELADA = "PENDING", "IN_PROGRESS", "COMPLETED", "CANCELLED"
_EMPATE = "AS"
# Con menos hoyos la vuelta no cuenta para la clasificación (la regla de lo social)
_MINIMO_DE_HOYOS = 9
# Quien mira no puede ver ese nombre (un bloqueo, una cuenta desactivada)
SIN_NOMBRE = "Jugador"


class LectorDePartidaRapidaAdapter(ILectorDeClasificaciones):
    """La tarjeta de un participante y la clasificación de la partida."""

    def __init__(
        self, compartida: GetSharedQuickMatchUseCase, campos: GolfCourseUnitOfWorkInterface
    ):
        self._compartida = compartida
        self._campos = campos

    async def lee(
        self,
        scope: ShareScope,
        target_id: UUID,
        quien: UserId,
        es_admin: bool,
        *,
        kind: ShareKind = ShareKind.STANDINGS,
        subject_id: UUID | None = None,
    ) -> ClasificacionLeida:
        try:
            vista = await self._compartida.execute(str(target_id), str(quien.value))
        except (QuickMatchNotFoundError, QuickMatchNotSharedError) as error:
            raise ShareTargetNotFoundError("Share target not found") from error
        if vista.status == _CANCELADA:
            raise ShareTargetNotFoundError("Cancelled")
        async with self._campos:
            campo = await self._campos.golf_courses.find_by_id(GolfCourseId(vista.golf_course_id))
        if campo is None:
            raise ShareTargetNotFoundError("Golf course not found")
        contexto = course_context_for(campo)
        tarjetas = {p.participant_id: _tarjeta(vista, p, [p], contexto) for p in vista.participants}
        nombre_del_campo = str(campo.name)
        # Sin nombre propio, la partida se llama como su campo
        titulo = vista.name or nombre_del_campo
        if kind is ShareKind.SCORECARD:
            return self._de_un_participante(vista, contexto, subject_id, titulo, nombre_del_campo)
        return self._clasificacion(vista, tarjetas, titulo, nombre_del_campo)

    def _de_un_participante(
        self, vista, contexto, subject_id, titulo: str, campo: str
    ) -> ClasificacionLeida:
        jugador = next((p for p in vista.participants if p.participant_id == subject_id), None)
        if jugador is None:
            raise ShareTargetNotFoundError("Participant not in the match")
        foursomes = vista.match_format == _FOURSOMES
        bando = (
            [p for p in vista.participants if p.team == jugador.team] if foursomes else [jugador]
        )
        tarjeta = _tarjeta(vista, bando[0], bando, contexto)
        return ClasificacionLeida(
            titulo=titulo,
            subtitulo=subtitulo(campo, tarjeta.hoyos),
            dia=vista.played_at.date() if vista.played_at else None,
            estado=_estado(vista.status),
            contenido=tarjeta,
            player_ids=tuple(p.user_id for p in bando),
        )

    def _clasificacion(self, vista, tarjetas, titulo, campo) -> ClasificacionLeida:
        if vista.status != _TERMINADA:
            raise ShareNotAvailableError(MotivoNoDisponible.NOT_FINISHED)
        if vista.match_format:
            return self._match_play(vista, titulo, campo)
        medal = vista.scoring_format == TipoDeTabla.MEDAL.value
        jugados = max((t.jugados for t in tarjetas.values()), default=0)
        cuentan = [
            p
            for p in vista.participants
            if jugados >= _MINIMO_DE_HOYOS and tarjetas[p.participant_id].jugados == jugados
        ]
        valores = [_valor(tarjetas[p.participant_id], medal) for p in cuentan]
        puestos = dict(
            zip(
                (p.participant_id for p in cuentan),
                rank(valores, [p.handicap for p in cuentan], higher_is_better=not medal),
                strict=True,
            )
        )
        filas = []
        for p in vista.participants:
            tarjeta = tarjetas[p.participant_id]
            puesto = puestos.get(p.participant_id)
            filas.append(
                FilaLeida(
                    user_id=p.user_id,
                    puesto=puesto.position if puesto else None,
                    empatado=puesto.tied if puesto else False,
                    nombre=_nombre(p),
                    valor=_valor(tarjeta, medal),
                    golpes_brutos=tarjeta.bruto,
                    golpes_netos=tarjeta.neto,
                    tras=tarjeta.jugados,
                    hcp=tarjeta.hcp_de_juego,
                )
            )
        filas.sort(key=lambda f: (f.puesto is None, f.puesto or 0))
        tipo = TipoDeTabla.MEDAL if medal else TipoDeTabla.STABLEFORD
        return ClasificacionLeida(
            titulo=titulo,
            # Sin nombre propio el título ya es el campo: no se repite
            subtitulo=campo if campo != titulo else None,
            dia=vista.played_at.date() if vista.played_at else None,
            estado=EstadoDelJuego.FINAL,
            contenido=TablaLeida(tipo, tuple(filas)),
            player_ids=(),
        )

    @staticmethod
    def _match_play(vista, titulo, campo) -> ClasificacionLeida:
        if vista.standing is None or not vista.standing.status:
            raise ShareNotAvailableError(MotivoNoDisponible.NO_RESULT)
        lados = _lados(vista.participants)
        resultado = vista.standing.status
        ganador = "HALVED" if resultado == _EMPATE else vista.standing.leading_team
        return ClasificacionLeida(
            titulo=titulo,
            # Sin nombre propio el título ya es el campo: no se repite
            subtitulo=campo if campo != titulo else None,
            dia=vista.played_at.date() if vista.played_at else None,
            estado=EstadoDelJuego.FINAL,
            contenido=PartidoRyder(
                formato=vista.match_format,
                equipo_a="",
                equipo_b="",
                jugadores_a=tuple(_nombre(p) for p in lados[0]),
                jugadores_b=tuple(_nombre(p) for p in lados[1]),
                resultado=resultado,
                ganador=ganador,
                hoyos=None,
            ),
            player_ids=tuple(p.user_id for p in (*lados[0], *lados[1])),
        )


def _estado(status: str) -> EstadoDelJuego | None:
    if status == _PENDIENTE:
        return None
    return EstadoDelJuego.LIVE if status == _EN_JUEGO else EstadoDelJuego.FINAL


def _nombre(p: SharedQuickMatchParticipantDTO) -> str:
    if p.name:
        return p.name
    partes = [x for x in (p.first_name, p.last_name) if x]
    return " ".join(partes) if partes else SIN_NOMBRE


def _valor(tarjeta: TarjetaDelJugador, medal: bool) -> int:
    return tarjeta.neto_al_par if medal else tarjeta.puntos or 0


def _lados(participantes) -> tuple[list, list]:
    """Los dos bandos por su equipo; en un individual sin equipos, el primero y el segundo."""
    a = [p for p in participantes if p.team == "A"]
    b = [p for p in participantes if p.team == "B"]
    if a and b:
        return a, b
    return list(participantes[:1]), list(participantes[1:2])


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
        hoyo(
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
        con_puntos=vista.match_format != _FOURSOMES,
        hoyos=hoyos,
    )
