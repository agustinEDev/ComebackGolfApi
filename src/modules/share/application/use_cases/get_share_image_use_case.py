"""Caso de uso: la imagen de un compartido, con el tema pedido (ADR-069)."""

from src.modules.share.application.dto.share_dto import (
    ShareImageRequestDTO,
    ShareImageResponseDTO,
)
from src.modules.share.application.exceptions import ShareNotFoundError
from src.modules.share.application.ports.lectura_port import IDestinosDeLosCompartidos
from src.modules.share.application.ports.servicios_port import (
    IPintorDeImagenes,
    IReferenciasDeLosCompartidos,
)
from src.modules.share.application.services.cache_de_imagenes import CacheDeImagenes
from src.modules.share.application.services.compartido_vivo import compartido_de
from src.modules.share.application.services.rutas_del_compartido import VERSION_DE_LA_IMAGEN
from src.modules.share.domain.repositories.share_unit_of_work_interface import (
    ShareUnitOfWorkInterface,
)


class GetShareImageUseCase:
    """
    Se pinta desde la instantánea cuando ni Cloudflare ni la caché del proceso la tienen:
    los dos temas valen con la misma referencia (la hoja de compartir enseña los dos). Un
    HEAD (`pintar` falso) nunca pinta. Sin destino, nada, aunque estuviera en la caché.
    """

    def __init__(
        self,
        uow: ShareUnitOfWorkInterface,
        destinos: IDestinosDeLosCompartidos,
        referencias: IReferenciasDeLosCompartidos,
        pintor: IPintorDeImagenes,
        cache: CacheDeImagenes,
    ):
        self._uow = uow
        self._destinos = destinos
        self._referencias = referencias
        self._pintor = pintor
        self._cache = cache

    async def execute(self, request: ShareImageRequestDTO) -> ShareImageResponseDTO:
        """
        Raises:
            ShareNotFoundError: Si no existe o su destino ya no existe
            PintorOcupadoError: Si no se pudo pintar
        """
        share, destino = await compartido_de(
            self._uow, self._destinos, self._referencias, request.referencia
        )
        if (
            destino is None
            or share.instantanea is None
            or share.kind is None
            or share.scope is None
        ):
            raise ShareNotFoundError("Share not found")
        # Con la revisión de la instantánea de ahora: tras anonimizarla, la pintada antes
        # (o una que acabe de pintar otra petición con la vieja) no vale
        clave = (
            share.huella,
            request.theme.value,
            VERSION_DE_LA_IMAGEN,
            hash(share.instantanea),
        )
        datos = self._cache.lee(clave)
        if datos is None and request.pintar:
            datos = await self._pintor.pinta(
                share.instantanea, share.kind, share.scope, request.theme, share.idioma, share.zona
            )
            self._cache.guarda(clave, datos)
        return ShareImageResponseDTO(datos=datos)
