"""
Lo que no se probó de una cuenta SIN verificar, fuera (#749, pre-captura).

Cuando alguien demuestra que el correo de una cuenta sin verificar es suyo (entra con
un proveedor que lo verificó, o restablece la contraseña con el enlace de su buzón), lo
que dejó quien la creó o le cambió el correo no vale: sus dispositivos, sus sesiones y
TODOS los proveedores (Google, y los que vengan) que hubiera vinculado. Dentro de la
transacción del que llama.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import NamedTuple

from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.services.encola_la_revocacion import encola_la_revocacion
from src.modules.user.application.services.revoca_sus_sesiones import revoca_sus_sesiones
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


class LoCerrado(NamedTuple):
    """Lo que se cerró: dispositivos, sesiones y los proveedores que se le quitaron; y las
    revocaciones de Apple encoladas, para intentarlas tras la transacción."""

    dispositivos: int
    tokens: int
    proveedores_quitados: tuple[OAuthProvider, ...]
    revocaciones: tuple[RevocacionPendiente, ...] = ()

    @property
    def vinculos_quitados(self) -> int:
        """Cuántos vínculos se quitaron (el `links_removed` del log)."""
        return len(self.proveedores_quitados)


async def cierra_lo_que_no_se_probo(
    uow: UserUnitOfWorkInterface,
    user_id: UserId,
    *,
    salvo: tuple[OAuthProvider, str] | None = None,
) -> LoCerrado:
    """
    Revoca dispositivos y sesiones y quita TODOS sus vínculos con proveedores, salvo el
    del que demuestra el correo (`salvo`: proveedor y su id), si ya estuviera. El refresh
    token de los que lo guardan (Apple) se encola para revocarlo (ADR-060).
    """
    dispositivos, tokens = await revoca_sus_sesiones(uow, user_id)
    quitados: list[OAuthProvider] = []
    encoladas: list[RevocacionPendiente] = []
    for vinculo in await uow.oauth_accounts.find_by_user_id(user_id):
        if salvo is not None and (vinculo.provider, vinculo.provider_user_id) == salvo:
            continue
        # Sus tokens (Apple), a la cola de revocaciones antes de perderlos (ADR-060)
        encoladas.extend(await encola_la_revocacion(uow, vinculo))
        await uow.oauth_accounts.delete(vinculo)
        quitados.append(vinculo.provider)
    return LoCerrado(dispositivos, tokens, tuple(quitados), tuple(encoladas))


async def manda_sin_romper(nombre: str, envio: Awaitable[bool]) -> None:
    """
    Manda un aviso tras la transacción: si falla o no sale, la operación ya está hecha
    y solo queda en el log. Los avisos de BE #753 lo comparten.
    """
    try:
        enviado = await envio
    except Exception as error:
        logger.error("%s failed: %s", nombre, type(error).__name__)
        return
    if not enviado:
        logger.error("%s was not sent", nombre)


async def avisa_de_la_toma(email_service: IEmailService, user: User, via: str) -> None:
    """
    Avisa al dueño, ya demostrado, de que se ha asegurado su cuenta (BE #753). Tras la
    transacción: si falla, la toma ya está hecha.
    """
    await manda_sin_romper(
        "Account secured notice",
        email_service.send_account_secured_notice(
            to_email=str(user.email.value), user_name=user.first_name, via=via
        ),
    )


async def avisa_de_google(email_service: IEmailService, user: User, linked: bool) -> None:
    """
    El aviso de Google vinculado o desvinculado (BE #753), tras la transacción y solo a
    un correo verificado. Si falla, la operación ya está hecha.
    """
    if not user.email_verified:
        return
    await manda_sin_romper(
        "Google account notice",
        email_service.send_google_account_notice(
            to_email=str(user.email.value), user_name=user.first_name, linked=linked
        ),
    )


async def avisa_de_apple(email_service: IEmailService, user: User, linked: bool) -> None:
    """
    El aviso de Apple vinculado o desvinculado (BE #753, ADR-060), como el de Google:
    tras la transacción y solo a un correo verificado. Si falla, la operación ya está hecha.
    """
    if not user.email_verified:
        return
    await manda_sin_romper(
        "Apple account notice",
        email_service.send_apple_account_notice(
            to_email=str(user.email.value), user_name=user.first_name, linked=linked
        ),
    )


async def avisa_del_vinculo(
    email_service: IEmailService, user: User, provider: OAuthProvider, linked: bool
) -> None:
    """
    El aviso de un proveedor vinculado o desvinculado. Cada proveedor del enum tiene el
    suyo (un test lo comprueba); uno sin aviso solo quedaría en el log.
    """
    aviso = _AVISOS_DEL_VINCULO.get(provider)
    if aviso is None:
        logger.warning("No link notice for provider %s yet", provider.value)
        return
    await aviso(email_service, user, linked)


# El correo de cada proveedor al vincularlo o desvincularlo
_AVISOS_DEL_VINCULO: dict[OAuthProvider, Callable[[IEmailService, User, bool], Awaitable[None]]] = {
    OAuthProvider.GOOGLE: avisa_de_google,
    OAuthProvider.APPLE: avisa_de_apple,
}
