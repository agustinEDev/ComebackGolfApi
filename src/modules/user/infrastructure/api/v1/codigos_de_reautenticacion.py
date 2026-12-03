"""
Los errores de la marca de reautenticación (BE #753), con su código para traducirlos. Los
comparten las rutas de Google y de Apple (ADR-060).
"""

from src.modules.user.infrastructure.api.v1.codigos_de_cuenta import (
    CURRENT_PASSWORD_INCORRECT,
    TEXTOS as TEXTOS_DE_CUENTA,
)

ACCOUNT_WITHOUT_PASSWORD = "ACCOUNT_WITHOUT_PASSWORD"  # nosec B105 - an error code, not a password
REAUTHENTICATION_REQUIRED = "REAUTHENTICATION_REQUIRED"
TEXTOS_DE_LA_REAUTENTICACION = {
    CURRENT_PASSWORD_INCORRECT: TEXTOS_DE_CUENTA[CURRENT_PASSWORD_INCORRECT],
    ACCOUNT_WITHOUT_PASSWORD: "This account has no password.",
    REAUTHENTICATION_REQUIRED: "Enter your current password first.",
}
