"""Puertos de servicios de compartir (ADR-069): las referencias y el pintor de imágenes."""

from abc import ABC, abstractmethod

from src.modules.share.domain.value_objects.instantanea import Instantanea
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope, Theme
from src.modules.user.domain.value_objects.language import Language


class IReferenciasDeLosCompartidos(ABC):
    """La referencia pública del enlace (`/c/<referencia>`) y su huella, lo único guardado."""

    @abstractmethod
    def nueva(self) -> str:
        """Una referencia nueva, aleatoria y no adivinable."""

    @abstractmethod
    def huella(self, referencia: str) -> str | None:
        """La huella de una referencia; None si no tiene la forma de una."""


class IPintorDeImagenes(ABC):
    """Pinta la imagen de una instantánea."""

    @abstractmethod
    async def pinta(
        self,
        instantanea: Instantanea,
        kind: ShareKind,
        scope: ShareScope,
        tema: Theme,
        idioma: Language,
        zona: str,
    ) -> bytes:
        """
        La imagen en PNG.

        Raises:
            PintorOcupadoError: Si no se pudo pintar a tiempo
        """
