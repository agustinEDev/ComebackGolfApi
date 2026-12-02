"""
Los rechazos del borrado de una cuenta (1 y 2 dic 2026).

Cada uno lleva su `error_code`: la ruta responde con un texto fijo por código, nunca
con el mensaje de la excepción (BE #562), y la app lo traduce.
"""


class AdminCannotDeleteOwnAccountError(Exception):
    """Un administrador no puede borrar su propia cuenta: la app se quedaría sin dueño."""

    error_code = "ADMIN_CANNOT_DELETE_OWN_ACCOUNT"


class AccountHasPasswordError(Exception):
    """La cuenta tiene contraseña: se confirma con ella, no con un código por correo."""

    error_code = "ACCOUNT_HAS_PASSWORD"  # nosec B105 - an error code, not a password


class ConfirmationMethodMismatchError(Exception):
    """
    Llega la confirmación que no toca: contraseña para una cuenta sin ella, o código
    para una cuenta con contraseña (o ninguna de las dos).
    """

    error_code = "CONFIRMATION_METHOD_MISMATCH"


class InvalidDeletionCodeError(Exception):
    """El código no es, ha caducado, ya se usó o se anuló al quinto fallo."""

    error_code = "INVALID_DELETION_CODE"


class AccountAnonymizedError(Exception):
    """
    La cuenta se anonimizó al borrarla (2 dic 2026): sus datos ya no están, así que no se
    puede reactivar ni volver a borrar.
    """

    error_code = "ACCOUNT_ANONYMIZED"
