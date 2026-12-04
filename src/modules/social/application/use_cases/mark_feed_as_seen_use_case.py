"""Caso de Uso: Dar el feed por visto."""

from collections.abc import Callable
from datetime import datetime

from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.errors.user_errors import UserNotFoundError
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.aviso_push import AvisoPush
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


class MarkFeedAsSeenUseCase:
    """
    Apaga el aviso de novedades del feed.

    Es una llamada aparte y no un efecto de leer el feed porque son dos
    intenciones distintas: cargar la primera pagina no significa haber visto lo
    que hay: el cliente pide el feed tambien para refrescarlo en segundo plano,
    y marcarlo ahi apagaria el aviso sin que nadie lo hubiera mirado.

    Guarda **el momento de la llamada** y no la fecha del ultimo evento
    devuelto: lo que se publique mientras el jugador lee vuelve a contar como
    novedad, que es lo que se espera de un aviso.

    **En UTC y sin zona**, como el `published_at` de los eventos con el que se
    compara. Antes usaba la hora local porque se comparaba con `occurred_at`,
    que el dominio escribía con la hora local; desde que el aviso cuenta por
    publicacion, la hora local la desplazaria lo que separe al servidor de UTC.

    Y **nunca hacia atras**: si la marca guardada es posterior a la de ahora
    (otro reloj, un ajuste de hora), se queda la guardada.
    """

    def __init__(
        self,
        user_uow: UserUnitOfWorkInterface,
        reloj: Callable[[], datetime] | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._user_uow = user_uow
        self._reloj = reloj or ahora_utc_sin_zona
        # Visto Actividad, el número del icono baja: en la misma transacción (ADR-063)
        self._buzon = buzon

    async def execute(self, user_id_raw: str) -> datetime | None:
        """Marca el feed como visto y devuelve la marca que queda guardada."""
        user_id = UserId(user_id_raw)
        visto_en = self._reloj()

        async with self._user_uow:
            user = await self._user_uow.users.find_by_id(user_id)
            if user is None:
                raise UserNotFoundError(f"User not found: {user_id_raw}")

            user.mark_feed_as_seen(visto_en)
            await self._user_uow.users.save(user)
            guardado = user.feed_last_seen_at
            await self._buzon.encola([AvisoPush.numero(user_id)])

        return guardado
