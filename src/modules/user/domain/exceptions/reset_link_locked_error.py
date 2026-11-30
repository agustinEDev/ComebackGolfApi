"""El enlace de restablecer, bloqueado tras varias contraseñas ya usadas (ADR-057)."""

from src.modules.user.domain.exceptions.invalid_reset_token_error import InvalidResetTokenError


class ResetLinkLockedError(InvalidResetTokenError):
    """
    El último «ya usada» que admite el tope del enlace lo gasta. Sigue siendo un
    enlace que no vale (la ruta y el log lo tratan igual), pero con su propio código:
    la pantalla puede decir por qué hay que pedir otro, en vez de «inválido o expirado».
    """

    error_code = "RESET_LINK_LOCKED"
    # Sin el número: el tope vive en la aplicación (RECHAZOS_POR_ENLACE)
    MENSAJE = "Enlace de reseteo bloqueado tras varias contraseñas ya usadas"

    def __init__(self, message: str = MENSAJE):
        super().__init__(message)
