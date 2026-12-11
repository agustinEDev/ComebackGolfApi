"""Caso de Uso: Publicar como acabo cada uno una partida rapida (BE-2, bloque D)."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from src.modules.golf_course.domain.entities.golf_course import GolfCourse
from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.golf_course.domain.services.stroke_context import StrokeContextBuilder
from src.modules.quick_match.application.services.match_play_result import match_play_reading
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.services.stroke_allocation_service import (
    ParticipantStrokes,
    StrokeAllocationService,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.social.application.avisos_de_actividad import publica_y_avisa
from src.modules.social.application.publication import stamp_for_publication
from src.modules.social.domain.entities.activity_event import ActivityEvent
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.social.domain.services.counted_round import (
    counting_units,
    holes_by_side,
    match_play_counts,
)
from src.modules.social.domain.services.ranking import Puesto, rank
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.match_play_scoring import MatchPlayScoring
from src.shared.domain.services.stroke_play_scoring import (
    NET_DOUBLE_BOGEY_OVER_PAR,
    StrokePlayScoring,
)
from src.shared.domain.value_objects.scoring_format import ScoringFormat

_EMPATE = "HALVED"
# El match play que no cuenta por los hoyos anotados (tabla del 22 oct, A)
_SIN_TERMINAR = "UNFINISHED"


@dataclass(frozen=True)
class _Totales:
    """La vuelta de uno sobre lo anotado, como la cuenta la clasificacion de la partida."""

    participant: QuickMatchParticipant
    points: int
    gross: int
    net: int
    par_played: int
    holes_played: int
    # Si jugo todos los hoyos de su tarjeta
    complete: bool

    @property
    def to_par(self) -> int:
        return self.net - self.par_played


@dataclass(frozen=True)
class _Lectura:
    match: QuickMatch
    course: GolfCourse
    scores: dict[ParticipantId, dict[int, int | None]]
    users: dict[UserId, User]
    strokes: dict[ParticipantId, ParticipantStrokes]
    # El índice con el que jugó cada uno la partida: el que desempata (H)
    handicaps: dict[ParticipantId, Decimal | None]
    # El fin leído, como VALOR: la versión con la que se escribe (API #146). No vale
    # mirarlo en `match` al escribir: con la sesión compartida, el candado
    # (populate_existing) refresca ese mismo objeto
    finished_at: datetime | None = None


def _fuera(match: QuickMatch, participant_id: ParticipantId) -> bool:
    """
    Si a ese jugador no se le publica: solo en una REABIERTA (vuelta a terminar) que tiene
    en su papelera. La primera publicación, y una republicación de las de siempre, le
    publican como hasta ahora: la papelera lo esconde al leer.
    """
    return match.reopened_at is not None and match.is_hidden_for(participant_id)


def _con_payload(evento: ActivityEvent, payload: dict[str, Any]) -> ActivityEvent:
    """El mismo evento (id, fecha, quién lo ve) con otro payload."""
    return ActivityEvent.reconstruct(
        id=evento.id,
        user_id=evento.user_id,
        type=evento.type,
        occurred_at=evento.occurred_at,
        source_match_id=evento.source_match_id,
        payload=payload,
        published_at=evento.published_at,
        visible_to_friends=evento.visible_to_friends,
    )


class PublishQuickMatchResultUseCase:
    """
    Al terminar una partida rapida, como acabo cada jugador con cuenta.

    - **Stableford o Medal**: su puesto, de cuantos, si lo comparte, sus puntos
      (o su neto y su resultado contra el par) y sus golpes. Tambien el ultimo:
      lo decidio Agustin (21 oct 2026). Jugando solo, sin puesto (D18).
    - **Match play**: ganado, perdido o empatado, el tanteo y contra quien,
      con `holes_played` y `decided_early` (si se cerro antes de tiempo).

    **El puesto no lo guarda nadie**: la clasificacion de la partida rapida la
    pinta el cliente (`StablefordCalculator.rankParticipants`). Aqui se cuenta
    igual —los mismos golpes repartidos que el detalle de la partida y las
    mismas reglas por hoyo, que estan portadas con paridad en
    `StrokePlayScoring`. Un empate a puntos (o a netos en Medal) lo deshace el
    menor hándicap índice con el que jugó cada uno; solo con el mismo exacto
    comparten puesto, y sin hándicap cuenta como 0 (tabla del 22 oct 2026,
    H). No lo desempatan los golpes. El orden lo fija el arnés de paridad
    (`scripts/generate_parity_fixtures.py`) para que el cliente no se separe.
    El match play sale del mismo motor que el historial de partidas
    (`MatchPlayScoring`).

    Los invitados cuentan en la clasificacion, pero no tienen donde publicar.

    **Cuando cuenta** (tabla del 22 oct 2026, A, `counted_round`): la
    referencia es el maximo de hoyos anotados; cuentan quienes tienen
    exactamente esos hoyos y al menos 9, y entre ellos se reparten puestos. Los
    demas salen con `unfinished: true`, sin puesto. En match play, sin terminar
    si los bandos no entregaron los mismos hoyos (9 o mas), salvo que se
    decidiera antes de tiempo. El resultado que pinta la propia partida no
    cambia: esto es solo lo social.
    """

    def __init__(
        self,
        social_uow: SocialUnitOfWorkInterface,
        quick_match_uow: QuickMatchUnitOfWorkInterface,
        golf_course_uow: GolfCourseUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        stroke_allocation: StrokeAllocationService | None = None,
        match_play: MatchPlayScoring | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._social_uow = social_uow
        # Los avisos al móvil, en la transacción que publica (ADR-063)
        self._buzon = buzon
        self._quick_match_uow = quick_match_uow
        self._golf_course_uow = golf_course_uow
        self._user_uow = user_uow
        self._stroke_allocation = stroke_allocation or StrokeAllocationService()
        self._match_play = match_play or MatchPlayScoring()

    async def execute(
        self,
        quick_match_id_raw: str,
        published_at: datetime | None = None,
        finished_by: UserId | None = None,
        only_for: Collection[UserId] | None = None,
    ) -> int:
        """
        Publica el resultado de cada jugador con cuenta y devuelve cuantos.
        `published_at`, la fecha con la que sale en Actividad si no es ahora. Con
        `only_for`, solo el de esos jugadores (quien ocupa el hueco reservado de una
        terminada, ADR-066): la clasificación es la de todos.
        """
        lectura = await self._leer(quick_match_id_raw)
        if lectura is None:
            return 0

        eventos = self._calcula(lectura)
        if only_for is not None:
            para = set(only_for)
            eventos = [e for e in eventos if e.user_id in para]
        if not eventos:
            return 0

        eventos = await stamp_for_publication(self._user_uow, eventos, published_at)
        async with self._social_uow:
            # La partida, otra vez y con bloqueo, dentro de la transaccion que
            # escribe: si se borro de verdad entre leerla y publicar, su tarjeta
            # quedaria apuntando a una partida que no existe (26 nov 2026). Sin
            # abrir su unidad de trabajo, que comparte sesion con esta
            sigue = await self._quick_match_uow.quick_matches.find_by_id_for_update(
                QuickMatchId(quick_match_id_raw)
            )
            # Y sigue terminada con el MISMO fin que se leyó (API #146): si el creador la
            # reabrió entretanto, lo leído ya no vale; si la terminó otra vez, publica
            # quien la terminó. `finished_at` hace de versión
            if sigue is None or not sigue.is_still_finished_as(lectura.finished_at):
                return 0
            # La papelera, en la partida bloqueada: quien la tiró entre leer y escribir
            # tampoco recibe (CodeRabbit). El total de la clasificación no cambia
            # Y solo a quien sigue en ella: el creador pudo liberar entretanto el hueco que
            # ocupó (ADR-066)
            # Lo calculado antes del bloqueo, otra vez con la partida releída bajo él: si
            # alguien ocupó o liberó un hueco entretanto, su rival o compañero ya es otro
            # (ADR-066); y solo a quien sigue en ella
            fresca = await self._lectura_de(sigue)
            if fresca is None:
                return 0
            payloads = {e.user_id: e.payload for e in self._calcula(fresca)}
            eventos = [
                _con_payload(e, payloads[e.user_id])
                for e in eventos
                if e.user_id in payloads and not _fuera(sigue, ParticipantId(e.user_id.value))
            ]
            if not eventos:
                return 0
            # Quien pulsó «Terminar» ya lo sabe: solo su número, sin sonido (ADR-063)
            silenciados = (finished_by,) if finished_by is not None else ()
            await publica_y_avisa(self._social_uow, self._buzon, eventos, silenciados=silenciados)
        return len(eventos)

    async def rewrite(self, quick_match_id_raw: str) -> None:
        """
        Reescribe en su sitio los resultados ya publicados de la partida: alguien ocupó o
        liberó un hueco reservado y su rival o compañero ya no es el mismo (ADR-066). Solo
        el payload de los que ya estaban (ni fecha, ni quién lo ve, ni avisos);
        nada nuevo para nadie. Se calcula con la partida releída BAJO su bloqueo: una
        reescritura que leyó antes de que alguien ocupara o liberara no pisa a la buena.
        """
        async with self._social_uow:
            # Sin abrir su unidad de trabajo, que comparte sesión con esta
            partida = await self._quick_match_uow.quick_matches.find_by_id_for_update(
                QuickMatchId(quick_match_id_raw)
            )
            if partida is None or partida.status != QuickMatchStatus.COMPLETED:
                return
            lectura = await self._lectura_de(partida)
            if lectura is None:
                return
            nuevos = {e.user_id: e.payload for e in self._calcula(lectura)}
            repo = self._social_uow.activity_events
            cambios = {
                e.id: nuevos[e.user_id]
                for e in await repo.find_from_source(
                    quick_match_id_raw, [ActivityEventType.QUICK_MATCH_FINISHED]
                )
                if e.user_id in nuevos
            }
            if cambios:
                await repo.update_payloads(cambios)

    def _calcula(self, lectura: _Lectura) -> list[ActivityEvent]:
        """Cómo acabó cada uno: la clasificación, o el match play."""
        if lectura.match.match_format is None:
            return self._clasificacion(lectura)
        return self._match_play_de(lectura)

    async def published_at_of(self, quick_match_id_raw: str) -> datetime | None:
        """
        Con qué fecha salió en Actividad cómo acabó la partida (la más antigua), o None si
        no hay nada publicado: donde va lo de quien ocupa después un hueco (ADR-066).
        """
        async with self._social_uow:
            eventos = await self._social_uow.activity_events.find_from_source(
                quick_match_id_raw, [ActivityEventType.QUICK_MATCH_FINISHED]
            )
        fechas = [e.published_at for e in eventos if e.published_at is not None]
        return min(fechas) if fechas else None

    # === Leer ===

    async def _leer(self, quick_match_id_raw: str) -> _Lectura | None:
        async with self._quick_match_uow, self._golf_course_uow, self._user_uow:
            match = await self._quick_match_uow.quick_matches.find_by_id(
                QuickMatchId(quick_match_id_raw)
            )
            if match is None or match.status != QuickMatchStatus.COMPLETED:
                return None
            return await self._lectura_de(match)

    async def _lectura_de(self, match: QuickMatch) -> _Lectura | None:
        """
        Lo que hace falta para calcular cómo acabó cada uno, de esa partida y sin abrir
        ninguna unidad de trabajo: quien llama decide la transacción (y el bloqueo).
        """
        course = await self._golf_course_uow.golf_courses.find_by_id(match.golf_course_id)
        if course is None:
            return None
        anotados = await self._quick_match_uow.quick_match_hole_scores.find_by_match(match.id)
        registrados = [p.user_id for p in match.participants if p.user_id is not None]
        users = {u.id: u for u in await self._user_uow.users.find_by_ids(registrados)}

        scores: dict[ParticipantId, dict[int, int | None]] = {}
        for anotado in anotados:
            scores.setdefault(anotado.participant_id, {})[anotado.hole_number] = anotado.score
        handicaps = self._indices(match, users)
        return _Lectura(
            match,
            course,
            scores,
            users,
            self._golpes(match, course, handicaps),
            handicaps,
            finished_at=match.finished_at,
        )

    @staticmethod
    def _indices(
        match: QuickMatch, users: dict[UserId, User]
    ) -> dict[ParticipantId, Decimal | None]:
        """El índice con el que juega cada uno: el fijado al empezar, o el de siempre."""
        handicaps: dict[ParticipantId, Decimal | None] = {}
        for p in match.participants:
            user: User | None = users.get(p.user_id) if p.user_id else None
            indice = p.effective_handicap(user.handicap.value if user and user.handicap else None)
            handicaps[p.participant_id] = None if indice is None else Decimal(str(indice))
        return handicaps

    def _golpes(
        self, match: QuickMatch, course: GolfCourse, handicaps: dict[ParticipantId, Decimal | None]
    ) -> dict[ParticipantId, ParticipantStrokes]:
        """El reparto de golpes de la partida, el mismo que da su detalle."""
        contexto = StrokeContextBuilder.build(course)
        return self._stroke_allocation.allocate(
            participants=match.participants,
            handicaps=handicaps,
            tee_ratings=contexto.tee_ratings,
            holes_by_stroke_index=contexto.holes_by_stroke_index,
            holes_by_stroke_index_by_tee=contexto.holes_by_tee,
            match_format=match.match_format,
            allowance_percentage=match.get_effective_allowance(),
            play_mode=match.play_mode,
        )

    # === Stableford y Medal ===

    def _clasificacion(self, lectura: _Lectura) -> list[ActivityEvent]:
        match = lectura.match
        es_medal = match.scoring_format == ScoringFormat.MEDAL
        # Solo quien anoto algo: sin hoyos no hay vuelta que clasificar
        vueltas = [
            totales
            for p in match.participants
            if (totales := self._totales(lectura, p)) is not None
        ]
        if not vueltas:
            return []

        # Cuentan los que tienen los hoyos de la referencia, 9 o mas (tabla
        # del 22 oct, A). Los demas salen «sin terminar»: ni puesto ni mejor
        # bruto, y no ocupan sitio en la clasificacion de nadie
        cuentan_ids = counting_units(
            {pid: hoyos.keys() for pid, hoyos in lectura.scores.items() if hoyos}
        )
        cuentan = [v for v in vueltas if v.participant.participant_id in cuentan_ids]
        puestos = self._puestos(lectura, cuentan, es_medal)
        # Uno solo que cuenta es como quien juega solo: sin puesto (D18, A5)
        hay_puesto = len(cuentan) > 1
        con_mejor_bruto = self._mejor_bruto(cuentan, puestos) if hay_puesto else set()

        eventos = []
        for vuelta in vueltas:
            user_id = vuelta.participant.user_id
            # Cuenta en la clasificación, pero en una reabierta a quien la tiró no se le
            # publica: para él la partida ya no existe (revisión API #146)
            if user_id is None or _fuera(match, vuelta.participant.participant_id):
                continue
            payload = self._payload_de_clasificacion(
                match,
                vuelta,
                puestos.get(vuelta.participant.participant_id),
                total_players=len(cuentan),
                hay_puesto=hay_puesto,
                con_mejor_bruto=con_mejor_bruto,
                es_medal=es_medal,
            )
            eventos.append(self._evento(match, user_id, payload))
        return eventos

    @staticmethod
    def _puestos(
        lectura: _Lectura, cuentan: list[_Totales], es_medal: bool
    ) -> dict[ParticipantId, Puesto]:
        """
        El puesto de cada uno que cuenta. A igual valor, delante el de menos
        hándicap; solo con el mismo comparten puesto (tabla del 22 oct 2026, H).
        """
        valores = [v.to_par if es_medal else v.points for v in cuentan]
        indices = [lectura.handicaps.get(v.participant.participant_id) for v in cuentan]
        return dict(
            zip(
                (v.participant.participant_id for v in cuentan),
                rank(valores, indices, higher_is_better=not es_medal),
                strict=True,
            )
        )

    @staticmethod
    def _payload_de_clasificacion(
        match: QuickMatch,
        vuelta: _Totales,
        puesto: Puesto | None,
        *,
        total_players: int,
        hay_puesto: bool,
        con_mejor_bruto: set[ParticipantId],
        es_medal: bool,
    ) -> dict[str, Any]:
        """Lo que cuenta el evento de la vuelta de un jugador en Stableford o Medal."""
        pid = vuelta.participant.participant_id
        payload: dict[str, Any] = {
            "golf_course_id": str(match.golf_course_id.value),
            "scoring_format": match.scoring_format.value if match.scoring_format else None,
            "holes_played": vuelta.holes_played,
            "gross_strokes": vuelta.gross,
            # Solo los que cuentan: «2.º de 2»
            "total_players": total_players,
            "position": puesto.position if puesto and hay_puesto else None,
            "tied": puesto.tied if puesto and hay_puesto else False,
            "unfinished": puesto is None,
            # La etiqueta «mejor bruto del grupo», solo si no gano: quien
            # gano ya tiene su titular. Si el 1.º tiene ese mismo bruto, nadie
            # la lleva; si la comparten varios, todos, con la marca (D)
            "best_gross_in_group": pid in con_mejor_bruto,
            "best_gross_tied": pid in con_mejor_bruto and len(con_mejor_bruto) > 1,
        }
        if es_medal:
            payload["net_strokes"] = vuelta.net
            payload["to_par"] = vuelta.to_par
        else:
            payload["points"] = vuelta.points
        return payload

    @staticmethod
    def _mejor_bruto(
        cuentan: list[_Totales], puestos: dict[ParticipantId, Puesto]
    ) -> set[ParticipantId]:
        """
        Quien lleva la etiqueta de mejor bruto (tabla del 22 oct, D): nadie si
        el mejor bruto es tambien de un 1.º; si no, todos los que lo comparten.
        Todos los que cuentan tienen los mismos hoyos, asi que se comparan.
        """
        mejor = min(v.gross for v in cuentan)
        con_el = [v for v in cuentan if v.gross == mejor]
        if any(puestos[v.participant.participant_id].position == 1 for v in con_el):
            return set()
        return {v.participant.participant_id for v in con_el}

    def _totales(self, lectura: _Lectura, p: QuickMatchParticipant) -> _Totales | None:
        """
        Puntos, bruto y neto de su vuelta, como `computeParticipantTotals` del
        cliente: contra la tarjeta de su barra, y la raya (recogio) a doble
        bogey neto, que no puntua.
        """
        anotados = lectura.scores.get(p.participant_id)
        if not anotados:
            return None
        golpes = lectura.strokes.get(p.participant_id)
        puntos = bruto = neto = par = hoyos = 0
        tarjeta = lectura.course.hole_card_for(p.tee_color, p.tee_gender)
        for hoyo in tarjeta:
            if hoyo.number not in anotados:
                continue
            recibe = golpes.strokes_on_hole(hoyo.number) if golpes else 0
            score = anotados[hoyo.number]
            hoyos += 1
            par += hoyo.par
            if score is None:
                # La raya: su doble bogey neto, `par + 2 + golpes recibidos`, de
                # bruto, y `par + 2` de neto (Agustin, 23 oct 2026)
                bruto += StrokePlayScoring.net_double_bogey(hoyo.par, recibe)
                neto += hoyo.par + NET_DOUBLE_BOGEY_OVER_PAR
                continue
            puntos += StrokePlayScoring.hole_points(score, hoyo.par, recibe)
            bruto += score
            neto += score - recibe
        if hoyos == 0:
            return None
        return _Totales(p, puntos, bruto, neto, par, hoyos, complete=hoyos == len(tarjeta))

    # === Match play ===

    def _match_play_de(self, lectura: _Lectura) -> list[ActivityEvent]:
        match = lectura.match
        bandos = match.team_rosters()
        if bandos is None:
            return []
        bando_a, bando_b = bandos

        # Sin un solo hoyo de nadie no hay nada que contar. Con hoyos pero
        # ninguno adjudicable (la ida frente a la vuelta, un rival sin anotar o
        # un fourball sin las cuatro bolas) si hay aviso: sin terminar, como lo
        # cuenta «Partidas juntos»
        if not any(lectura.scores.get(p) for p in (*bando_a, *bando_b)):
            return []
        # El mismo calculo que el historial de partidas y el cara a cara
        resultado = match_play_reading(match, lectura.scores, lectura.strokes, self._match_play)
        hoyos_a = holes_by_side(lectura.scores, bando_a, match.match_format)
        hoyos_b = holes_by_side(lectura.scores, bando_b, match.match_format)
        # Cuenta si se decidio antes de tiempo o si los dos bandos entregaron
        # los mismos hoyos, 9 o mas (tabla del 22 oct, A). Si no, «sin
        # terminar» y sin tanteo: un 1UP tras un hoyo no es una victoria
        cuenta = resultado.winner is not None and match_play_counts(
            hoyos_a, hoyos_b, resultado.decided_early
        )

        eventos = []
        for p in match.participants:
            if p.user_id is None or _fuera(match, p.participant_id):
                continue
            mio = bando_a if p.participant_id in bando_a else bando_b
            payload = {
                "golf_course_id": str(match.golf_course_id.value),
                "match_format": match.match_format.value if match.match_format else None,
                "holes_played": resultado.holes_played,
                # Cerrado antes de tiempo (un 3&2): el tanteo ya dice cuantos
                # hoyos se jugaron. Si no y cuenta con menos de 18, el cliente
                # añade «· N hoyos» (Agustin, 22 oct 2026)
                "decided_early": resultado.decided_early,
                "outcome": (
                    self._lado(resultado.winner, "A" if mio is bando_a else "B")
                    if cuenta and resultado.winner is not None
                    else _SIN_TERMINAR
                ),
                "score": resultado.score if cuenta else None,
                "unfinished": not cuenta,
                "partners": [
                    self._quien(o) for o in match.participants if o.participant_id in mio and o != p
                ],
                "opponents": [
                    self._quien(o) for o in match.participants if o.participant_id not in mio
                ],
            }
            eventos.append(self._evento(match, p.user_id, payload))
        return eventos

    @staticmethod
    def _quien(p: QuickMatchParticipant) -> dict[str, Any]:
        """El rival o compañero: el id de quien tiene cuenta; el nombre del invitado."""
        if p.user_id is not None:
            return {"user_id": str(p.user_id.value), "name": None}
        return {"user_id": None, "name": p.guest_name}

    @staticmethod
    def _lado(ganador: str | None, bando: str) -> str:
        if ganador == _EMPATE or ganador is None:
            return "HALVED"
        return "WON" if ganador == bando else "LOST"

    @staticmethod
    def _evento(match: QuickMatch, user_id: UserId, payload: dict[str, Any]) -> ActivityEvent:
        return ActivityEvent.create(
            user_id=user_id,
            type=ActivityEventType.QUICK_MATCH_FINISHED,
            occurred_at=match.played_at,
            source_match_id=str(match.id.value),
            payload=payload,
        )
