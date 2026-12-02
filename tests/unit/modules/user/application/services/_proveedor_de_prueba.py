"""Un segundo proveedor de identidad, solo para los tests: la regla vale para cualquiera."""

from enum import StrEnum
from typing import cast

from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider


class _ProveedorDePrueba(StrEnum):
    """Un proveedor que no es Google (el sistema solo conoce Google por ahora)."""

    OTRO = "otro"


OTRO = cast(OAuthProvider, _ProveedorDePrueba.OTRO)
