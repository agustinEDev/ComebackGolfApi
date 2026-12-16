"""Caso de uso: la imagen de un compartido, con el tema pedido (ADR-068)."""

from src.modules.share.application.dto.share_dto import ShareImageRequestDTO
from src.modules.share.application.exceptions import ShareNotFoundError
from src.modules.share.application.ports.lectura_port import IDestinosDeLosCompartidos
from src.modules.share.application.ports.servicios_port import (
    IPintorDeImagenes,
    IReferenciasDeLosCompartidos,
)
from src.modules.share.application.use_cases.compartido_vivo import compartido_de
from src.modules.share.domain.repositories.share_unit_of_work_interface import (
    ShareUnitOfWorkInterface,
)


class GetShareImageUseCase:
    """
    Se pinta desde la instantánea cada vez que Cloudflare no la tiene: los dos temas
    valen con la misma referencia (la hoja de compartir enseña los dos). Sin destino, nada.
    """

    def __init__(
        self,
        uow: ShareUnitOfWorkInterface,
        destinos: IDestinosDeLosCompartidos,
        referencias: IReferenciasDeLosCompartidos,
        pintor: IPintorDeImagenes,
    ):
        self._uow = uow
        self._destinos = destinos
        self._referencias = referencias
        self._pintor = pintor

    async def execute(self, request: ShareImageRequestDTO) -> bytes:
        """
        Raises:
            ShareNotFoundError: Si no existe o su destino ya no existe
            PintorOcupadoError: Si no se pudo pintar a tiempo
        """
        share, competicion = await compartido_de(
            self._uow, self._destinos, self._referencias, request.referencia
        )
        if competicion is None or share.instantanea is None:
            raise ShareNotFoundError("Share not found")
        return await self._pintor.pinta(
            share.instantanea, share.scope, request.theme, share.idioma, share.zona
        )
