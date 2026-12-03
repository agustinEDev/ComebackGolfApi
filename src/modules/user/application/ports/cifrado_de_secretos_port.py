"""
Cifrado de Secretos - Application Layer Port

Cifra lo que hay que guardar o mandar y no se puede leer fuera de la API (ADR-060): el
refresh token de Apple en la base de datos y el sello de vuelta en la URL. Cada uso
tiene su contexto (los datos asociados del cifrado autenticado): un texto cifrado para
uno no se descifra como si fuera del otro.
"""

from abc import ABC, abstractmethod

# Los contextos: uno por uso, con versión
CONTEXTO_REFRESH_TOKEN_DE_APPLE = b"comebackgolf/apple-refresh-token/v1"
CONTEXTO_SELLO_DE_VUELTA = b"comebackgolf/apple-return-ticket/v1"


class SecretoIlegibleError(ValueError):
    """No se pudo descifrar: manipulado, de otro contexto o con una clave que ya no está."""


class ICifradoDeSecretos(ABC):
    """Cifrado autenticado con contexto."""

    @abstractmethod
    def cifra(self, texto: str, *, contexto: bytes) -> str:
        """El texto cifrado, en ASCII seguro para una URL y para la base de datos."""

    @abstractmethod
    def descifra(self, cifrado: str, *, contexto: bytes) -> str:
        """
        El texto en claro.

        Raises:
            SecretoIlegibleError: Manipulado, de otro contexto o de una clave desconocida
        """
