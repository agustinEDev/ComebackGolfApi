"""El enlace de restablecer, bloqueado tras tres contraseñas ya usadas (ADR-057)."""

from src.modules.user.domain.exceptions.invalid_reset_token_error import InvalidResetTokenError


class ResetLinkLockedError(InvalidResetTokenError):
    """
    El tercer «ya usada» con el mismo enlace lo gasta. Sigue siendo un enlace que
    no vale (la ruta y el log lo tratan igual), pero con su propio código: la
    pantalla puede decir por qué hay que pedir otro, en vez de «inválido o expirado».
    """

    error_code = "RESET_LINK_LOCKED"
    MENSAJE = "Enlace de reseteo bloqueado tras 3 contraseñas ya usadas"

    def __init__(self, message: str = MENSAJE):
        super().__init__(message)
