"""Caso de uso: la ficha pública de un compartido, la de la página /c/ (ADR-068)."""

from src.modules.share.application.dto.share_dto import (
    EstadoDelCompartido,
    PublicShareRequestDTO,
    PublicShareResponseDTO,
)
from src.modules.share.application.ports.lectura_port import IDestinosDeLosCompartidos
from src.modules.share.application.ports.servicios_port import IReferenciasDeLosCompartidos
from src.modules.share.application.services.compartido_vivo import compartido_de
from src.modules.share.application.services.rutas_del_compartido import ruta_de_la_imagen
from src.modules.share.application.textos_del_compartido import chip, etiqueta, titular
from src.modules.share.domain.repositories.share_unit_of_work_interface import (
    ShareUnitOfWorkInterface,
)


class GetPublicShareUseCase:
    """
    Sin sesión: lo que ya dice la imagen (etiqueta, chip, título, quién) y su ruta. Con
    sesión, además la pantalla del destino, que aplica su propia regla al entrar. Si el
    destino ya no existe, solo GONE.
    """

    def __init__(
        self,
        uow: ShareUnitOfWorkInterface,
        destinos: IDestinosDeLosCompartidos,
        referencias: IReferenciasDeLosCompartidos,
    ):
        self._uow = uow
        self._destinos = destinos
        self._referencias = referencias

    async def execute(self, request: PublicShareRequestDTO) -> PublicShareResponseDTO:
        """
        Raises:
            ShareNotFoundError: Si la referencia no es de ningún compartido
        """
        share, destino = await compartido_de(
            self._uow, self._destinos, self._referencias, request.referencia
        )
        instantanea = share.instantanea
        if destino is None or instantanea is None or share.kind is None or share.scope is None:
            return PublicShareResponseDTO(state=EstadoDelCompartido.GONE)
        return PublicShareResponseDTO(
            state=EstadoDelCompartido.OK,
            kind=share.kind,
            scope=share.scope,
            theme=share.theme,
            language=share.idioma.value,
            label=etiqueta(share.kind, share.scope, share.idioma, instantanea.contenido),
            chip=chip(instantanea, share.idioma, share.zona),
            title=instantanea.titulo,
            subtitle=instantanea.subtitulo,
            sharer_name=instantanea.quien_comparte,
            headline=titular(instantanea, share.kind, share.scope, share.idioma),
            image_path=ruta_de_la_imagen(request.referencia, share.theme),
            open_path=destino.ruta if request.viewer_id is not None else None,
        )
