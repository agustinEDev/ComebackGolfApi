"""Repositorio SQLAlchemy de los enlaces de invitación (ADR-066)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.repositories.invite_link_repository_interface import (
    InviteLinkRepositoryInterface,
)
from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.invite_link.infrastructure.persistence.mappers.invite_link_mapper import (
    invite_links_table,
)
from src.modules.user.domain.value_objects.user_id import UserId

# Insertar, y si choca con uno que se anula a la vez, otra vez
_INTENTOS = 3


def _del_destino(target_id: UUID, personal_for: UUID | None) -> list:
    """El de grupo de un destino, o el personal de su hueco (el hueco en `target_id`)."""
    c = invite_links_table.c
    if personal_for is None:
        return [c.target_id == target_id, c.parent_target_id.is_(None)]
    return [c.target_id == personal_for, c.parent_target_id == target_id]


def _de_grupo_de_partida(target_kind: InviteTargetKind, personal_for: UUID | None) -> bool:
    """
    Una partida rápida no tiene enlace de grupo (ADR-067): uno que dejara la versión
    anterior durante el despliegue nunca sale como vivo.
    """
    return target_kind is InviteTargetKind.QUICK_MATCH and personal_for is None


def _columnas_del_destino(link: InviteLink) -> dict:
    """Dónde va el destino en la tabla: uno personal guarda su hueco en `target_id`."""
    if link.personal_for is None:
        return {"target_id": link.target_id, "parent_target_id": None}
    return {"target_id": link.personal_for, "parent_target_id": link.target_id}


class SQLAlchemyInviteLinkRepository(InviteLinkRepositoryInterface):
    """Sobre la sesión de la petición."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def find_by_id(self, link_id: InviteLinkId) -> InviteLink | None:
        return await self._session.get(InviteLink, link_id)

    async def find_by_id_for_update(self, link_id: InviteLinkId) -> InviteLink | None:
        return await self._session.get(
            InviteLink, link_id, with_for_update=True, populate_existing=True
        )

    async def find_by_id_for_share(self, link_id: InviteLinkId) -> InviteLink | None:
        return await self._session.get(
            InviteLink, link_id, with_for_update={"read": True}, populate_existing=True
        )

    async def count_created_by_since(self, user_id: UserId, since: datetime) -> int:
        """Por el índice de `created_by`: los de un usuario son pocos."""
        c = invite_links_table.c
        resultado = await self._session.execute(
            select(func.count())
            .select_from(invite_links_table)
            .where(c.created_by == user_id, c.created_at >= since)
        )
        return resultado.scalar_one()

    async def last_for_target(
        self, target_kind: InviteTargetKind, target_id: UUID
    ) -> InviteLink | None:
        c = invite_links_table.c
        resultado = await self._session.execute(
            select(InviteLink)
            .where(
                c.target_kind == target_kind,
                c.target_id == target_id,
                c.parent_target_id.is_(None),
            )
            .order_by(c.created_at.desc(), c.id.desc())
            .limit(1)
        )
        return resultado.scalars().first()

    async def find_live_for_target(
        self, target_kind: InviteTargetKind, target_id: UUID, personal_for: UUID | None = None
    ) -> InviteLink | None:
        if _de_grupo_de_partida(target_kind, personal_for):
            return None
        c = invite_links_table.c
        resultado = await self._session.execute(
            select(InviteLink)
            .where(
                c.target_kind == target_kind,
                c.revoked_at.is_(None),
                *_del_destino(target_id, personal_for),
            )
            # Releído: el de la sesión pudo anularse en otra transacción
            .execution_options(populate_existing=True)
        )
        return resultado.scalars().first()

    async def lock_target(self, target_kind: InviteTargetKind, target_id: UUID) -> None:
        """Un bloqueo consultivo de la transacción, con la clave del destino."""
        await self._session.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended(f"{target_kind.value}:{target_id}", 0)
                )
            )
        )

    async def add_unless_one_is_live(self, link: InviteLink) -> InviteLink:
        """
        `INSERT ... ON CONFLICT DO NOTHING` sobre el índice único parcial: si otra petición
        creó el suyo a la vez, no falla, y se devuelve el que quedó. Una anulación de antes
        ya está escrita: `update` la vuelca al momento, y el índice la ve. Si el que chocó
        se anula antes de leerlo, se vuelve a intentar.
        """
        for _ in range(_INTENTOS):
            insertado = await self._session.execute(
                insert(invite_links_table)
                .values(
                    id=link.id,
                    target_kind=link.target_kind,
                    created_by=link.created_by,
                    created_at=link.created_at,
                    revoked_at=link.revoked_at,
                    requires_approval=link.requires_approval,
                    **_columnas_del_destino(link),
                )
                .on_conflict_do_nothing(
                    # El de siempre: uno vivo por destino o por hueco (ADR-067)
                    index_elements=["target_kind", "target_id"],
                    index_where=text("revoked_at IS NULL"),
                )
                .returning(invite_links_table.c.id)
            )
            if insertado.first() is not None:
                guardado = await self.find_by_id(link.id)
                if guardado is not None:
                    return guardado
            vivo = await self.find_live_for_target(
                link.target_kind, link.target_id, link.personal_for
            )
            if vivo is not None:
                return vivo
        raise RuntimeError("Invite link conflict without a live link")

    async def update(self, link: InviteLink) -> None:
        self._session.add(link)
        await self._session.flush()
