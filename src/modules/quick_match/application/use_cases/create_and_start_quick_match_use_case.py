"""Caso de Uso: Crear e iniciar una Partida Rapida en una sola peticion (FE #848)."""

from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.dto.quick_match_dto import (
    CreateAndStartQuickMatchRequestDTO,
    CreateAndStartQuickMatchResponseDTO,
    QuickStartFriendDTO,
    QuickStartGuestDTO,
)
from src.modules.quick_match.application.exceptions import (
    FriendUserNotFoundError,
    InvalidParticipantError,
    PendingSettingsChangedError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.mappers.quick_match_mapper import QuickMatchDTOMapper
from src.modules.quick_match.application.ports.bloqueos_con_los_jugadores_interface import (
    IBloqueosConLosJugadores,
)
from src.modules.quick_match.application.services.bloqueos_al_anadir import exige_sin_bloqueos
from src.modules.quick_match.application.services.la_que_ya_hay import la_que_ya_hay
from src.modules.quick_match.application.services.numero_del_icono import numeros_de_la_partida
from src.modules.quick_match.application.services.roster_checks import (
    Tee,
    check_course_and_tees,
    check_friends,
    profile_handicaps,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.repositories.quick_match_repository_interface import (
    DuplicateQuickMatchIdError,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.application.services.cuenta_activa import bloquea_la_cuenta_activa
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.play_mode import PlayMode
from src.shared.domain.value_objects.scoring_format import ScoringFormat


def _tee(color: str | None, gender: str | None) -> Tee:
    return (TeeColor(color) if color else None, Gender(gender) if gender else None)


class CreateAndStartQuickMatchUseCase:
    """
    Crea la partida con todos sus jugadores, la inicia y fija los hándicaps.

    El asistente ya no crea nada hasta «Confirmar e iniciar» (FE #848): crearla
    en el primer paso dejaba una partida «Pendiente» a quien salía a medias. Salvo para
    invitar por WhatsApp (ADR-067): entonces la guarda sin empezar (`from_wizard`), fuera de
    «Mis partidas» hasta empezar y borrada a las 24 h si se abandona; esta petición, con su
    id, la completa y la empieza.
    Todo se monta sobre el agregado en memoria —los ids salen de Python, nada
    pide a la BD entre un paso y otro— y se guarda UNA vez al final: si algo
    falla, no queda nada.

    El id lo manda el cliente: si la respuesta se pierde con mala cobertura y
    se reintenta, se devuelve la partida que ya existe en vez de crear otra.

    Las lecturas de fuera (campo, usuarios, amistades) van antes de guardar: la
    sesión es compartida y salir de un `async with` anidado hace commit a mitad.
    """

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        golf_course_uow: GolfCourseUnitOfWorkInterface,
        social_uow: SocialUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
        bloqueos: IBloqueosConLosJugadores | None = None,
    ):
        self._uow = uow
        # Al iniciar la guardada: un amigo con un bloqueo con quien ya entró (ADR-067)
        self._bloqueos = bloqueos
        self._golf_course_uow = golf_course_uow
        self._social_uow = social_uow
        self._user_uow = user_uow
        # El número del icono, en la misma transacción que la partida (ADR-063)
        self._buzon = buzon

    async def execute(
        self, request: CreateAndStartQuickMatchRequestDTO
    ) -> CreateAndStartQuickMatchResponseDTO:
        creator_id = UserId(request.creator_id)
        quick_match_id = QuickMatchId(request.quick_match_id)

        # Un reintento con el mismo id: la que ya hay, sin volver a validar
        # nada —se validó al crearla— ni crear otra. Si es la que el asistente guardó sin
        # empezar (con los sitios de WhatsApp, ADR-067), se completa y se empieza
        ya = await la_que_ya_hay(self._uow, quick_match_id, creator_id)
        if ya is not None:
            # Solo la que guardó el asistente: otra pendiente con ese id, como antes
            if ya.status.is_pending() and ya.from_wizard:
                return await self._empieza_la_pendiente(ya, request)
            return await self._la_que_hay(ya, creator_id)

        creator_tee = _tee(request.creator_tee_color, request.creator_tee_gender)
        await check_course_and_tees(
            self._golf_course_uow,
            GolfCourseId(request.golf_course_id),
            [creator_tee, *(_tee(p.tee_color, p.tee_gender) for p in request.participants)],
        )

        quick_match = QuickMatch.create(
            id=quick_match_id,
            creator_id=creator_id,
            golf_course_id=GolfCourseId(request.golf_course_id),
            match_format=MatchFormat(request.match_format) if request.match_format else None,
            scoring_format=(
                ScoringFormat(request.scoring_format) if request.scoring_format else None
            ),
            name=request.name,
            allowance_percentage=request.allowance_percentage,
            play_mode=PlayMode(request.play_mode),
            creator_tee_color=creator_tee[0],
            creator_tee_gender=creator_tee[1],
        )
        # La plantilla primero, en el orden en que se añadieron: repetidos, el
        # propio creador, cupo y equipos los dice el dominio antes de preguntar
        # a nadie por nada
        self._monta(quick_match, request)
        friend_ids = _amigos(request)
        await check_friends(self._user_uow, self._social_uow, creator_id, friend_ids)

        # El `participant_id` de un registrado es su UserId
        quick_match.start([ParticipantId(sid) for sid in request.scorer_user_ids])
        quick_match.freeze_handicaps(
            await profile_handicaps(self._user_uow, [creator_id, *friend_ids])
        )

        try:
            async with self._uow:
                # Las cuentas, activas y bloqueadas hasta guardar (ADR-059): un amigo
                # desactivado o borrado es como uno que no existe
                await bloquea_la_cuenta_activa(self._user_uow.users, creator_id)
                for friend_id in friend_ids:
                    await bloquea_la_cuenta_activa(
                        self._user_uow.users, friend_id, si_no=FriendUserNotFoundError
                    )
                await self._uow.quick_matches.add(quick_match)
                await self._buzon.encola(numeros_de_la_partida(quick_match))
        except DuplicateQuickMatchIdError:
            # Dos peticiones que se cruzan: las dos vieron que no existía y la otra la
            # guardó antes. No es un fallo: es la misma partida (de otro creador, 409). Si
            # la otra la guardó sin empezar desde el asistente, el mismo camino de iniciarla
            ya = await la_que_ya_hay(self._uow, quick_match_id, creator_id)
            if ya is None:
                raise
            if ya.status.is_pending() and ya.from_wizard:
                return await self._empieza_la_pendiente(ya, request)
            return await self._la_que_hay(ya, creator_id)

        return CreateAndStartQuickMatchResponseDTO(
            quick_match=await QuickMatchDTOMapper.to_response_dto(
                quick_match, self._user_uow, requester_id=creator_id
            ),
            created=True,
        )

    def _monta(
        self,
        quick_match: QuickMatch,
        request: CreateAndStartQuickMatchRequestDTO,
        guardada: bool = False,
    ) -> None:
        """
        Los jugadores de la petición, en su orden, y los hándicaps cambiados. En la guardada
        por el asistente (`guardada`), un amigo que ya está dentro (entró con su enlace,
        ADR-067) no se vuelve a añadir; en una nueva, un repetido es un error.
        """
        for player in request.participants:
            participant = self._participant(player)
            ya_dentro = (
                guardada
                and isinstance(player, QuickStartFriendDTO)
                and quick_match.is_participant(participant.participant_id)
            )
            if not ya_dentro:
                quick_match.add_participant(participant)
            # El hándicap cambiado de un amigo, junto a él: el del invitado ya
            # va dentro de su participante
            if isinstance(player, QuickStartFriendDTO) and player.handicap is not None:
                quick_match.set_participant_handicap(participant.participant_id, player.handicap)
        if request.creator_handicap is not None:
            quick_match.set_participant_handicap(
                ParticipantId(request.creator_id), request.creator_handicap
            )

    async def _empieza_la_pendiente(
        self, leida: QuickMatch, request: CreateAndStartQuickMatchRequestDTO
    ) -> CreateAndStartQuickMatchResponseDTO:
        """
        La que el asistente guardó sin empezar para los sitios de WhatsApp (ADR-067): se
        completa con los jugadores de la petición y se empieza. Lo del alta (campo, formato,
        porcentaje, modo y barra del creador) tiene que ser el de la guardada: si la petición
        trae otro, 409 (la web no deja cambiarlo con un invitado por WhatsApp). Ya empezada
        entre medias (un reintento que se cruza), la que hay. Bloquea la partida y después
        las cuentas, como ocupar un hueco: sin esperas en cruz con quien entra a la vez.

        Raises:
            PendingSettingsChangedError: Si lo del alta no es el de la guardada
        """
        creator_id = UserId(request.creator_id)
        _exige_lo_guardado(leida, request)
        await check_course_and_tees(
            self._golf_course_uow,
            leida.golf_course_id,
            [_tee(p.tee_color, p.tee_gender) for p in request.participants],
        )
        friend_ids = _amigos(request)
        await check_friends(self._user_uow, self._social_uow, creator_id, friend_ids)
        async with self._uow:
            quick_match = await self._uow.quick_matches.find_by_id_for_update(leida.id)
            empieza = quick_match is not None and quick_match.status.is_pending()
            if quick_match is not None and empieza:
                # Las cuentas, activas y bloqueadas hasta guardar (ADR-059), ya con la
                # partida bloqueada: el orden de ocupar un hueco con el enlace
                await bloquea_la_cuenta_activa(self._user_uow.users, creator_id)
                for friend_id in friend_ids:
                    await bloquea_la_cuenta_activa(
                        self._user_uow.users, friend_id, si_no=FriendUserNotFoundError
                    )
                # Un bloqueo entre un amigo que se añade y quien ya entró con su enlace
                await exige_sin_bloqueos(
                    self._bloqueos,
                    quick_match,
                    [
                        f
                        for f in friend_ids
                        if not quick_match.is_participant(ParticipantId(f.value))
                    ],
                )
                self._monta(quick_match, request, guardada=True)
                # Los perfiles, antes de empezar (ver StartQuickMatchUseCase), y dentro
                # de la transacción: también los que entraron con su enlace
                perfiles = await profile_handicaps(
                    self._user_uow,
                    [p.user_id for p in quick_match.participants if p.user_id is not None],
                )
                quick_match.start([ParticipantId(sid) for sid in request.scorer_user_ids])
                quick_match.freeze_handicaps(perfiles)
                await self._uow.quick_matches.update(quick_match)
                await self._buzon.encola(numeros_de_la_partida(quick_match))
        if quick_match is None or not empieza:
            existing = await self._already_created(leida.id, creator_id)
            if existing is None:
                # La borraron entre medias («Cancelar» en otra pestaña, o a las 24 h)
                raise QuickMatchNotFoundError(f"Quick match not found: {leida.id}")
            return existing
        return CreateAndStartQuickMatchResponseDTO(
            quick_match=await QuickMatchDTOMapper.to_response_dto(
                quick_match, self._user_uow, requester_id=creator_id
            ),
            created=True,
        )

    async def _la_que_hay(
        self, partida: QuickMatch, creator_id: UserId
    ) -> CreateAndStartQuickMatchResponseDTO:
        """La que ya había (un reintento): `created` false."""
        return CreateAndStartQuickMatchResponseDTO(
            quick_match=await QuickMatchDTOMapper.to_response_dto(
                partida, self._user_uow, requester_id=creator_id
            ),
            created=False,
        )

    async def _already_created(
        self, quick_match_id: QuickMatchId, creator_id: UserId
    ) -> CreateAndStartQuickMatchResponseDTO | None:
        """La partida con ese id si ya la creó este creador; de otro, 409."""
        existing = await la_que_ya_hay(self._uow, quick_match_id, creator_id)
        return None if existing is None else await self._la_que_hay(existing, creator_id)

    @staticmethod
    def _participant(player: QuickStartFriendDTO | QuickStartGuestDTO) -> QuickMatchParticipant:
        color, gender = _tee(player.tee_color, player.tee_gender)
        if isinstance(player, QuickStartFriendDTO):
            return QuickMatchParticipant.for_user(
                UserId(player.friend_user_id),
                team=player.team,
                tee_color=color,
                tee_gender=gender,
            )
        try:
            return QuickMatchParticipant.for_guest(
                player.first_name,
                player.last_name,
                handicap=player.handicap,
                team=player.team,
                tee_color=color,
                tee_gender=gender,
                reserved_for_link=player.reserved_for_link,
            )
        except ValueError as e:
            # Un nombre que solo era espacios: una petición que no vale
            raise InvalidParticipantError(str(e)) from e


def _amigos(request: CreateAndStartQuickMatchRequestDTO) -> list[UserId]:
    """Los amigos de la petición, por su cuenta."""
    return [
        UserId(p.friend_user_id) for p in request.participants if isinstance(p, QuickStartFriendDTO)
    ]


def _exige_lo_guardado(guardada: QuickMatch, request: CreateAndStartQuickMatchRequestDTO) -> None:
    """
    Lo del alta de la petición, igual que el de la guardada por el asistente (ADR-067).

    Raises:
        PendingSettingsChangedError: Si el campo, el formato, el porcentaje, el modo o la
            barra del creador no son los guardados
    """
    creador = guardada.find_participant(guardada.creator_participant_id)
    pedido = (
        request.golf_course_id,
        request.match_format,
        request.scoring_format,
        request.allowance_percentage,
        request.play_mode,
        request.creator_tee_color,
        request.creator_tee_gender,
    )
    guardado = (
        guardada.golf_course_id.value,
        guardada.match_format.value if guardada.match_format else None,
        guardada.scoring_format.value if guardada.scoring_format else None,
        guardada.allowance_percentage,
        guardada.play_mode.value,
        creador.tee_color.value if creador and creador.tee_color else None,
        creador.tee_gender.value if creador and creador.tee_gender else None,
    )
    if pedido != guardado:
        raise PendingSettingsChangedError(
            "The saved pending quick match has other settings than this request."
        )
