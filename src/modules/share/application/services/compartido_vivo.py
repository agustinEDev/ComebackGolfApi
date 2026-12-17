"""
El compartido de una referencia, comprobando que su destino sigue existiendo (ADR-068).
Lo comparten la ficha pública y la imagen.
"""

from src.modules.share.application.exceptions import ShareNotFoundError
from src.modules.share.application.ports.lectura_port import Destino, IDestinosDeLosCompartidos
from src.modules.share.application.ports.servicios_port import IReferenciasDeLosCompartidos
from src.modules.share.domain.entities.share import Share
from src.modules.share.domain.repositories.share_unit_of_work_interface import (
    ShareUnitOfWorkInterface,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


async def compartido_de(
    uow: ShareUnitOfWorkInterface,
    destinos: IDestinosDeLosCompartidos,
    referencias: IReferenciasDeLosCompartidos,
    referencia: str,
) -> tuple[Share, Destino | None]:
    """
    El compartido y su destino; None si el destino ya no existe, y entonces se vacía la
    instantánea (una sola vez: después ni se pregunta).

    Raises:
        ShareNotFoundError: Si la referencia tiene mala forma (sin tocar la base) o no
            es de ninguno
    """
    huella = referencias.huella(referencia)
    if huella is None:
        raise ShareNotFoundError("Share not found")
    async with uow:
        share = await uow.shares.find_by_huella(huella)
    if share is None:
        raise ShareNotFoundError("Share not found")
    # Sin destino ya (o de un tipo que esta versión no sabe leer): ni se pregunta
    if share.sin_destino or share.scope is None:
        return share, None
    # Fuera de la transacción propia: la lectura del destino confirma la suya
    destino = await destinos.pantalla_de(share.scope, share.target_id)
    if destino is None:
        share.marcar_sin_destino(ahora_utc_sin_zona())
        async with uow:
            await uow.shares.update(share)
    return share, destino
