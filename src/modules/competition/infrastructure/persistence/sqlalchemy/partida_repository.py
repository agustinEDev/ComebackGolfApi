"""Las partidas de stroke play, en Postgres (#251, PR 4)."""

import uuid
from collections.abc import Sequence
from datetime import date

from sqlalchemy import delete, exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.competition.domain.entities.partida import Partida
from src.modules.competition.domain.policies.marcadores_en_cadena import MarcadoresEnCadena
from src.modules.competition.domain.repositories.partida_repository_interface import (
    PartidaRepositoryInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.estado_de_tarjeta import EstadoDeTarjeta
from src.modules.competition.domain.value_objects.estado_partida import EstadoPartida
from src.modules.competition.domain.value_objects.jugador_de_partida import (
    JugadorDePartida,
)
from src.modules.competition.domain.value_objects.partida_id import PartidaId
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.competition.infrastructure.persistence.sqlalchemy.mappers import (
    competitions_table,
    rounds_table,
    tee_group_players_table,
    tee_groups_table,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_en_utc


class SQLAlchemyPartidaRepository(PartidaRepositoryInterface):
    """Una fila por partida y una por jugador; la hora sale de la hoja, no de aquí."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def reemplazar_franja(self, round_id: RoundId, partidas: Sequence[Partida]) -> None:
        # Los jugadores se van con su partida (ON DELETE CASCADE)
        await self._session.execute(
            delete(tee_groups_table).where(tee_groups_table.c.round_id == round_id)
        )
        await self.anadir(partidas)

    async def anadir(self, partidas: Sequence[Partida]) -> None:
        ahora = ahora_en_utc()
        for partida in partidas:
            await self._session.execute(
                tee_groups_table.insert().values(
                    id=str(partida.id),
                    competition_id=partida.competition_id,
                    round_id=partida.round_id,
                    number=partida.numero,
                    status=partida.estado.value,
                    created_at=ahora,
                    updated_at=ahora,
                )
            )
            await self._meter_jugadores(partida)

    async def guardar(self, partidas: Sequence[Partida]) -> None:
        ahora = ahora_en_utc()
        for partida in partidas:
            await self._session.execute(
                update(tee_groups_table)
                .where(tee_groups_table.c.id == str(partida.id))
                .values(number=partida.numero, status=partida.estado.value, updated_at=ahora)
            )
            await self._session.execute(
                delete(tee_group_players_table).where(
                    tee_group_players_table.c.group_id == str(partida.id)
                )
            )
            await self._meter_jugadores(partida)

    async def borrar(self, partidas: Sequence[Partida]) -> None:
        if not partidas:
            return
        await self._session.execute(
            delete(tee_groups_table).where(tee_groups_table.c.id.in_([str(p.id) for p in partidas]))
        )

    async def find_by_id(self, partida_id: PartidaId) -> Partida | None:
        encontradas = await self._donde(tee_groups_table.c.id == str(partida_id))
        return encontradas[0] if encontradas else None

    async def find_by_id_for_update(self, partida_id: PartidaId) -> Partida | None:
        encontradas = await self._donde(
            tee_groups_table.c.id == str(partida_id), para_actualizar=True
        )
        return encontradas[0] if encontradas else None

    async def de_la_franja(self, round_id: RoundId) -> list[Partida]:
        return await self._donde(tee_groups_table.c.round_id == round_id)

    async def de_la_competicion(self, competition_id: CompetitionId) -> list[Partida]:
        return await self._donde(tee_groups_table.c.competition_id == competition_id)

    async def de_las_competiciones(self, competition_ids: list[CompetitionId]) -> list[Partida]:
        if not competition_ids:
            return []
        return await self._donde(tee_groups_table.c.competition_id.in_(competition_ids))

    async def del_jugador(self, competition_id: CompetitionId, user_id: UserId) -> list[Partida]:
        jugadores = tee_group_players_table
        return await self._donde(
            (tee_groups_table.c.competition_id == competition_id)
            & tee_groups_table.c.id.in_(
                select(jugadores.c.group_id).where(jugadores.c.user_id == user_id)
            )
        )

    async def existe_en_la_competicion(self, competition_id: CompetitionId) -> bool:
        """Si la competición tiene alguna partida, con un EXISTS: sin cargarlas."""
        partidas = tee_groups_table
        return bool(
            await self._session.scalar(
                select(exists().where(partidas.c.competition_id == competition_id))
            )
        )

    async def franjas_sin_acabar(self, jugadas_hasta: date) -> list[RoundId]:
        partidas = tee_groups_table
        filas = await self._session.execute(
            select(partidas.c.round_id)
            .join(rounds_table, rounds_table.c.id == partidas.c.round_id)
            .join(competitions_table, competitions_table.c.id == partidas.c.competition_id)
            .where(
                partidas.c.status != EstadoPartida.COMPLETED.value,
                rounds_table.c.round_date <= jugadas_hasta,
                competitions_table.c.status == CompetitionStatus.IN_PROGRESS.value,
            )
            .distinct()
            .order_by(partidas.c.round_id)
        )
        return [fila.round_id for fila in filas]

    async def existe_con_jugador(self, user_id: UserId) -> bool:
        jugadores = tee_group_players_table
        return bool(
            await self._session.scalar(select(exists().where(jugadores.c.user_id == user_id)))
        )

    async def _meter_jugadores(self, partida: Partida) -> None:
        if not partida.jugadores:
            return
        await self._session.execute(
            tee_group_players_table.insert(),
            [
                {
                    "group_id": str(partida.id),
                    "round_id": partida.round_id,
                    "user_id": jugador.user_id,
                    "position": posicion,
                    "handicap_index": jugador.handicap,
                    "playing_handicap": jugador.playing_handicap,
                    "tee_color": jugador.tee_color,
                    "tee_gender": jugador.tee_gender,
                    "strokes_by_hole": list(jugador.golpes_por_hoyo),
                    "pars_by_hole": list(jugador.par_por_hoyo),
                    "card_status": partida.estados_de_tarjeta[jugador.user_id].value,
                    "marks_user_id": partida.marcadores.get(jugador.user_id),
                    "brought_in": jugador.user_id in partida.traidos,
                    "played": jugador.user_id in partida.jugaron,
                }
                for posicion, jugador in enumerate(partida.jugadores, start=1)
            ],
        )

    async def _donde(self, condicion, para_actualizar: bool = False) -> list[Partida]:
        """Las partidas que cumplen la condición, por franja y número, con sus jugadores."""
        consulta = (
            select(tee_groups_table)
            .where(condicion)
            .order_by(tee_groups_table.c.round_id, tee_groups_table.c.number)
        )
        if para_actualizar:
            consulta = consulta.with_for_update()
        grupos = (await self._session.execute(consulta)).all()
        if not grupos:
            return []
        jugadores = tee_group_players_table
        filas = (
            await self._session.execute(
                select(jugadores)
                .where(jugadores.c.group_id.in_([g.id for g in grupos]))
                .order_by(jugadores.c.group_id, jugadores.c.position)
            )
        ).all()
        por_grupo: dict[str, list] = {}
        for fila in filas:
            por_grupo.setdefault(fila.group_id, []).append(fila)
        return [self._partida(grupo, por_grupo.get(grupo.id, [])) for grupo in grupos]

    @staticmethod
    def _partida(grupo, filas) -> Partida:
        marcadores = {
            fila.user_id: fila.marks_user_id for fila in filas if fila.marks_user_id is not None
        }
        quedan = [
            fila.user_id
            for fila in filas
            if not EstadoDeTarjeta(fila.card_status).fuera_de_la_partida()
        ]
        # Guardadas antes del 11 oct 2026, quien se retiró seguía en el círculo:
        # se rehace entre los que quedan, como se hace ahora al retirarse
        if any(u not in quedan for par in marcadores.items() for u in par):
            marcadores = MarcadoresEnCadena.de(quedan)
        return Partida(
            id=PartidaId(uuid.UUID(grupo.id)),
            competition_id=grupo.competition_id,
            round_id=grupo.round_id,
            numero=grupo.number,
            jugadores=[
                JugadorDePartida(
                    user_id=fila.user_id,
                    handicap=fila.handicap_index,
                    playing_handicap=fila.playing_handicap,
                    tee_color=fila.tee_color,
                    tee_gender=fila.tee_gender,
                    golpes_por_hoyo=tuple(fila.strokes_by_hole),
                    par_por_hoyo=tuple(fila.pars_by_hole),
                )
                for fila in filas
            ],
            marcadores=marcadores,
            estado=EstadoPartida(grupo.status),
            estados_de_tarjeta={fila.user_id: EstadoDeTarjeta(fila.card_status) for fila in filas},
            traidos={fila.user_id for fila in filas if fila.brought_in},
            tocada_el=grupo.updated_at,
            jugaron={fila.user_id for fila in filas if fila.played},
        )

    async def competiciones_con_los_dos(
        self, user_id: UserId, other_id: UserId
    ) -> list[CompetitionId]:
        grupos, jugadores = tee_groups_table, tee_group_players_table

        def de(uid: UserId):
            return (
                select(grupos.c.competition_id)
                .join(jugadores, jugadores.c.group_id == grupos.c.id)
                .where(jugadores.c.user_id == uid)
            )

        resultado = await self._session.execute(
            select(grupos.c.competition_id)
            .where(grupos.c.competition_id.in_(de(user_id)))
            .where(grupos.c.competition_id.in_(de(other_id)))
            .distinct()
        )
        return list(resultado.scalars().all())

    async def con_los_dos(self, user_id: UserId, other_id: UserId) -> list[Partida]:
        jugadores = tee_group_players_table

        def de(uid: UserId):
            return tee_groups_table.c.id.in_(
                select(jugadores.c.group_id).where(jugadores.c.user_id == uid)
            )

        return await self._donde(de(user_id) & de(other_id))

    async def completadas_de_jugadores(self, user_ids: Sequence[UserId]) -> list[Partida]:
        if not user_ids:
            return []
        jugadores = tee_group_players_table
        return await self._donde(
            (tee_groups_table.c.status == EstadoPartida.COMPLETED.value)
            & tee_groups_table.c.id.in_(
                select(jugadores.c.group_id).where(jugadores.c.user_id.in_(list(user_ids)))
            )
        )
