"""
Errores del módulo user que la API traduce a su código HTTP en un solo sitio.

La respuesta es la que daba cada ruta con su `except X: raise HTTPException(código, str(e))`:
el código de aquí y {"detail": str(e)}. Lo registra la composition root
(`src/config/codigos_de_error.py`). Un error que en alguna ruta da otro código, o un texto
propio, se sigue traduciendo en esa ruta.
"""

from fastapi import status

from src.modules.user.domain.errors.handicap_errors import (
    FichaFederativaNoCompatibleError,
    HandicapNotFoundError,
)
from src.modules.user.domain.errors.user_errors import (
    AccountNoLongerActiveError,
    AliasAlreadyTakenError,
    AvatarUploadNotFoundError,
    AvatarUploadTooLargeError,
    ImageProcessingBusyError,
    InvalidAvatarImageError,
    TermsAcceptanceRequiredError,
    UserNotFoundError,
)
from src.modules.user.domain.value_objects.email import InvalidEmailError
from src.modules.user.domain.value_objects.ficha_federativa import LicenciaFederativaNoValidaError

CODIGOS: dict[type[Exception], int] = {
    # 400: la petición no tiene sentido para el estado o las reglas del juego
    InvalidAvatarImageError: status.HTTP_400_BAD_REQUEST,
    # Un correo no válido, también uno del dominio de las cuentas borradas (2 dic 2026)
    InvalidEmailError: status.HTTP_400_BAD_REQUEST,
    # La ficha federativa que confirma no es de las compatibles con su nombre (23 dic 2026)
    FichaFederativaNoCompatibleError: status.HTTP_400_BAD_REQUEST,
    LicenciaFederativaNoValidaError: status.HTTP_400_BAD_REQUEST,
    # 401: la cuenta de la sesión se desactivó o se borró a mitad (como sin cuenta)
    AccountNoLongerActiveError: status.HTTP_401_UNAUTHORIZED,
    # 404: no existe (o no se le deja ver)
    AvatarUploadNotFoundError: status.HTTP_404_NOT_FOUND,
    HandicapNotFoundError: status.HTTP_404_NOT_FOUND,
    UserNotFoundError: status.HTTP_404_NOT_FOUND,
    # 409: choca con lo que ya hay
    AliasAlreadyTakenError: status.HTTP_409_CONFLICT,
    # 413: la subida pasa del tamaño máximo
    AvatarUploadTooLargeError: status.HTTP_413_CONTENT_TOO_LARGE,
    # 422: datos que no se pueden procesar
    TermsAcceptanceRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 503: ahora no se puede, más tarde sí (otras imágenes ocupan el turno, SB-01)
    ImageProcessingBusyError: status.HTTP_503_SERVICE_UNAVAILABLE,
}

# Las que llevan además su `error_code` en la raíz: IMAGES_BUSY, con el texto aprobado
# «Ahora mismo se están procesando otras imágenes...» (SB-01, 16 nov 2026)
CON_SU_CODIGO: frozenset[type[Exception]] = frozenset({ImageProcessingBusyError})
