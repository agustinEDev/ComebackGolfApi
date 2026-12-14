"""Caso de Uso: Publicar en el feed los logros de una vuelta terminada."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.social.application.avisos_de_actividad import publica_y_avisa
from src.modules.social.application.exclusive_achievements import (
    EXCLUSIVE_TYPES,
    PLAYED_AT,
    as_iso,
    first_on_each_course,
    keep_only_the_oldest,
    lock_players,
    utc_naive,
)
from src.modules.social.application.ports.player_course_history_interface import (
    PlayerCourseHistoryInterface,
)
from src.modules.social.application.ports.player_differentials_interface import (
    PlayerDifferentialsInterface,
)
from src.modules.social.application.publication import stamp_for_publication
from src.modules.social.domain.entities.activity_event import ActivityEvent
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.social.domain.services.achievement_detector import (
    AchievementDetector,
    DetectedAchievement,
    PlayedHole,
)
from src.modules.social.domain.services.personal_best import record_context
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.countable_round import countable_holes

# Cuántas partidas del jugador se miran para saber si estrena campo. Un jugador
# con más historia que esto ya no estrena nada que importe recordar.
MAX_HISTORY_LOOKUP = 200


def _fuera_de_la_tarjeta(partida: QuickMatch, evento: ActivityEvent) -> bool:
    """
    Si ese logro no se le publica: uno de su tarjeta, en una reabierta que tiene en su
    papelera. Su «campo nuevo» sí (la partida lo retiene); la primera publicación, igual.
    """
    return (
        evento.type is not ActivityEventType.NEW_COURSE
        and partida.reopened_at is not None
        and partida.is_hidden_for(ParticipantId(evento.user_id.value))
    )


@dataclass(frozen=True)
class _RoundToJudge:
    """
    La vuelta de un jugador reducida a lo que hace falta para juzgarla.

    Existe para que la lectura y el juicio no se mezclen: aquí ya no hay
    entidades de `quick_match` ni de `golf_course`, así que juzgar no puede
    volver a la base de datos sin querer.
    """

    user_id: UserId
    match_id: str
    golf_course_id: str
    occurred_at: datetime
    holes: list[PlayedHole]
    # Con la publicacion apagada el logro se guarda solo para el
    visible_to_friends: bool


class PublishRoundAchievementsUseCase:
    """
    Publica los logros de una partida rápida recién terminada.

    **Solo se publica hacia delante** (decisión de producto en BE #175): no hay
    backfill, así que este caso de uso es el único que crea eventos y solo se
    dispara al cerrar una partida. El feed nace vacío y se llena solo.

    Publica para **todos los participantes con cuenta**, no solo para quien
    cierra la partida: el birdie es de quien lo hizo. Los invitados no tienen
    dónde publicar.

    Nunca interrumpe el cierre de la partida. Un fallo aquí no puede impedir que
    una partida se dé por terminada — el feed es accesorio y la tarjeta no.
    """

    def __init__(
        self,
        social_uow: SocialUnitOfWorkInterface,
        quick_match_uow: QuickMatchUnitOfWorkInterface,
        golf_course_uow: GolfCourseUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        differentials: PlayerDifferentialsInterface,
        history: PlayerCourseHistoryInterface,
        detector: AchievementDetector | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._social_uow = social_uow
        # Los avisos al móvil, en la transacción que publica (ADR-063)
        self._buzon = buzon
        self._quick_match_uow = quick_match_uow
        self._golf_course_uow = golf_course_uow
        self._user_uow = user_uow
        self._differentials = differentials
        self._history = history
        self._detector = detector or AchievementDetector()

    async def execute(
        self,
        quick_match_id_raw: str,
        only_new_course: bool = False,
        published_at: datetime | None = None,
        only_for: Collection[UserId] | None = None,
    ) -> int:
        """
        Publica lo que merezca publicarse y devuelve cuántos eventos creó.

        El récord se mide contra las vueltas de días ANTERIORES a esta
        (`record_context`, Agustín, 23 oct 2026): una ya cerrada pero jugada
        después no es la marca que esta mejora.

        `only_new_course` publica solo su «campo nuevo»: es como hereda una
        partida rapida el de un torneo que se reabre, sin volver a publicar el
        resto de sus logros.

        «Campo nuevo» es exclusivo por fecha real (22 oct 2026): sale si esta
        partida es la primera vez que el jugador piso el campo (al menos un
        hoyo, aunque la tarjeta no valga para los demas logros) y, bajo el
        candado del jugador, solo si no hay otro publicado anterior; los
        posteriores se retiran (`keep_only_the_oldest`).

        `published_at`, la fecha con la que sale en Actividad si no es ahora.
        """
        # Fase 1: leer. Todo lo que hace falta de la partida, en un solo paso y
        # con las unidades de trabajo abiertas lo justo
        vueltas, visibles, version = await self._leer_vueltas(quick_match_id_raw)
        if only_for is not None:
            # Solo para esos jugadores: quien hereda un «campo nuevo». Los demas
            # de la partida no lo tenian por la que se borro
            para = set(only_for)
            visibles = {user_id: v for user_id, v in visibles.items() if user_id in para}
            # Y solo sus vueltas: quien ocupa el hueco de una terminada (ADR-066)
            vueltas = [v for v in vueltas if v.user_id in para]
        if only_new_course:
            # Solo lo exclusivo: no se juzgan las tarjetas
            vueltas = []

        # Fase 2: juzgar. Fuera de cualquier unidad de trabajo abierta, porque
        # preguntar por el diferencial vuelve a entrar en estas mismas —el puerto
        # se apoya en las estadísticas del jugador, que consultan quick_match y
        # golf_course— y anidar dos `async with` sobre la misma sesión la
        # cerraría antes de tiempo
        eventos: list[ActivityEvent] = []
        for vuelta in vueltas:
            contexto = record_context(
                await self._differentials.round_differentials(vuelta.user_id),
                lambda r: r.source_id == quick_match_id_raw,
            )
            logros = self._detector.detect(holes=vuelta.holes, context=contexto)
            eventos.extend(
                self._a_eventos(
                    logros,
                    vuelta.user_id,
                    vuelta.match_id,
                    vuelta.golf_course_id,
                    vuelta.occurred_at,
                    len(vuelta.holes),
                    vuelta.visible_to_friends,
                )
            )

        eventos.extend(await self._campo_nuevo(quick_match_id_raw, visibles))
        if not eventos:
            return 0

        # Fase 3: publicar
        # Una fecha para toda la publicacion y el interruptor de ahora mismo
        eventos = await stamp_for_publication(self._user_uow, eventos, published_at)
        async with self._social_uow:
            partida = await self._sigue_igual(quick_match_id_raw, version)
            if partida is None:
                return 0
            # La papelera, en la partida bloqueada (CodeRabbit): en una reabierta, quien la
            # tiró entre leer y escribir tampoco recibe los logros de su tarjeta
            # Y solo a quien sigue en ella: el creador pudo liberar entretanto el hueco que
            # ocupó (ADR-066)
            eventos = [
                e
                for e in eventos
                if partida.is_participant(ParticipantId(e.user_id.value))
                and not _fuera_de_la_tarjeta(partida, e)
            ]
            if not eventos:
                return 0
            repo = self._social_uow.activity_events
            await lock_players(repo, [e.user_id for e in eventos if e.type in EXCLUSIVE_TYPES])
            eventos = await keep_only_the_oldest(
                repo, eventos, is_own=lambda e: e.source_match_id == quick_match_id_raw
            )
            await publica_y_avisa(self._social_uow, self._buzon, eventos)

        return len(eventos)

    async def _sigue_igual(
        self, quick_match_id_raw: str, version: datetime | None
    ) -> "QuickMatch | None":
        """
        Si la partida sigue ahi, terminada con el mismo fin que se leyo, mirado con
        bloqueo DENTRO de la transaccion que escribe (26 nov 2026). Entre leerla y
        publicar puede haberse borrado de verdad —su jugador la termina y la tira
        acto seguido—, y sus logros quedarian en Actividad apuntando a una partida
        que no existe. O puede haberla reabierto su creador (API #146): sus logros
        saldrian de una partida en juego; y si la termino otra vez, publica quien la
        termino (`finished_at` hace de version). Devuelve la partida bloqueada, o None.

        Sin abrir la unidad de trabajo de partidas: comparte sesion con la de
        Actividad, y cerrarla confirmaria antes de tiempo. El bloqueo pone en
        fila a esta publicacion y al borrado: primero la partida, despues los
        jugadores, el mismo orden en los dos.
        """
        partida = await self._quick_match_uow.quick_matches.find_by_id_for_update(
            QuickMatchId(quick_match_id_raw)
        )
        if partida is None or not partida.is_still_finished_as(version):
            return None
        return partida

    async def republish_new_course(
        self, quick_match_id_raw: str, only_for: Collection[UserId] | None = None
    ) -> int:
        """
        Vuelve a publicar solo su «campo nuevo»: hereda el de un torneo
        reabierto, o el de una partida rapida que se ha borrado. Con `only_for`,
        solo para esos jugadores: los que lo heredan. Sin el, para todos los que
        la jugaron, como al reabrir un torneo.
        """
        return await self.execute(quick_match_id_raw, only_new_course=True, only_for=only_for)

    async def _campo_nuevo(
        self, quick_match_id_raw: str, visibles: dict[UserId, bool]
    ) -> list[ActivityEvent]:
        """
        El «campo nuevo» de quien piso el campo por primera vez en esta partida,
        segun el historial: el mismo criterio que los torneos (al menos un
        hoyo), asi que vale tambien una tarjeta incompleta.
        """
        if not visibles:
            return []
        rondas = await self._history.played_rounds(list(visibles))
        return [
            ActivityEvent.create(
                user_id=user_id,
                type=ActivityEventType.NEW_COURSE,
                occurred_at=primera.instant,
                source_match_id=primera.source_id,
                payload={
                    "golf_course_id": primera.golf_course_id,
                    "holes_played": primera.holes_played,
                    PLAYED_AT: as_iso(primera.instant),
                },
                visible_to_friends=visibles[user_id],
            )
            for (user_id, _), primera in first_on_each_course(rondas).items()
            if primera.source_id == quick_match_id_raw and user_id in visibles
        ]

    async def _leer_vueltas(
        self, quick_match_id_raw: str
    ) -> tuple[list["_RoundToJudge"], dict[UserId, bool], datetime | None]:
        """
        Las vueltas computables de la partida, ya reducidas a lo que hay que
        juzgar, y si cada participante con cuenta publica para sus amigos.

        Deja resuelto aquí todo lo que necesita base de datos —quién publica, qué
        hoyos cuentan, quién estrena campo— para que juzgar no tenga que volver. Y el
        fin leído, la versión con la que se escribe (API #146).
        """
        async with self._quick_match_uow, self._golf_course_uow, self._user_uow:
            match = await self._quick_match_uow.quick_matches.find_by_id(
                QuickMatchId(quick_match_id_raw)
            )
            if match is None or match.status != QuickMatchStatus.COMPLETED:
                return [], {}, None

            course = await self._golf_course_uow.golf_courses.find_by_id(match.golf_course_id)
            if course is None:
                return [], {}, None

            scores = await self._quick_match_uow.quick_match_hole_scores.find_by_match(match.id)

            vueltas: list[_RoundToJudge] = []
            visibles: dict[UserId, bool] = {}
            for participant in match.participants:
                if participant.is_guest or participant.user_id is None:
                    continue

                # Con la publicacion apagada tambien se publica, pero solo para
                # el: el interruptor decide lo que ven los demas, no lo que ve
                # uno de si mismo
                user = await self._user_uow.users.find_by_id(participant.user_id)
                if user is None:
                    continue
                visibles[participant.user_id] = user.share_activity
                # En una reabierta y terminada otra vez, quien la tiró a su papelera no
                # recibe los logros de su tarjeta (revisión API #146): para él ya no
                # existe. Su «campo nuevo» sí, oculto como todo lo de esa partida: la
                # partida sigue reteniéndolo frente a otra vuelta posterior (26 nov). La
                # primera publicación, como siempre: la papelera lo esconde al leer
                if match.reopened_at is not None and match.is_hidden_for(
                    participant.participant_id
                ):
                    continue

                scores_by_hole = {
                    score.hole_number: score.score
                    for score in scores
                    if score.participant_id == participant.participant_id
                }
                # El par y el índice son de la barra que juega: un birdie se
                # mide contra el par de su tarjeta, no contra el del campo
                jugados = countable_holes(
                    scores_by_hole,
                    course.hole_card_for(participant.tee_color, participant.tee_gender),
                )
                if jugados is None:
                    # Tarjeta incompleta: si no vale para la media, no vale para
                    # presumir (BE #173). Su «campo nuevo» si, que lo decide
                    # el historial
                    continue

                vueltas.append(
                    _RoundToJudge(
                        user_id=participant.user_id,
                        match_id=str(match.id.value),
                        golf_course_id=str(match.golf_course_id.value),
                        occurred_at=utc_naive(match.played_at),
                        visible_to_friends=user.share_activity,
                        holes=[
                            # La raya (score nulo: el jugador recogio) es un
                            # hoyo jugado, juzgado como doble bogey: no inventa
                            # ningun logro, y el birdie de otro hoyo de la
                            # misma vuelta se sigue pudiendo presumir
                            PlayedHole.of(hole.number, hole.par, scores_by_hole[hole.number])
                            for hole in jugados
                        ],
                    )
                )

        return vueltas, visibles, match.finished_at

    def _a_eventos(
        self,
        logros: list[DetectedAchievement],
        user_id: UserId,
        match_id: str,
        golf_course_id: str,
        occurred_at: datetime,
        holes_played: int,
        visible_to_friends: bool,
    ) -> list[ActivityEvent]:
        """Convierte los logros detectados en entradas del feed."""
        return [
            ActivityEvent.create(
                user_id=user_id,
                type=logro.type,
                occurred_at=occurred_at,
                source_match_id=match_id,
                payload=self._payload(logro, golf_course_id, holes_played),
                visible_to_friends=visible_to_friends,
            )
            for logro in logros
        ]

    @staticmethod
    def _payload(
        logro: DetectedAchievement, golf_course_id: str, holes_played: int
    ) -> dict[str, Any]:
        """
        El detalle propio de cada tipo, para que el feed no tenga que ir a
        buscarlo a otras tablas al pintar la entrada.
        """
        payload: dict[str, Any] = {
            "golf_course_id": golf_course_id,
            "holes_played": holes_played,
        }
        if logro.count > 1:
            payload["count"] = logro.count
        if logro.holes:
            payload["holes"] = list(logro.holes)
        if logro.detail:
            payload.update(logro.detail)
        return payload
