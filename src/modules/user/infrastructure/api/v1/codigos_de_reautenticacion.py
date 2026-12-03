"""
Los errores de la marca de reautenticación (BE #753), con su código para traducirlos. Los
comparten las rutas de Google y de Apple (ADR-060), y el código por correo de las cuentas
sin contraseña (ADR-061).
"""

from src.modules.user.application.use_cases.reauthenticate_use_case import (
    InvalidReauthenticationCodeError,
)
from src.modules.user.application.use_cases.request_reauthentication_code_use_case import (
    ReauthenticationCodeNotSentError,
    ReauthenticationEmailUnreachableError,
    ReauthenticationNeedsVerifiedEmailError,
)
from src.modules.user.domain.exceptions import AccountHasPasswordError
from src.modules.user.infrastructure.api.v1.codigos_de_cuenta import (
    CURRENT_PASSWORD_INCORRECT,
    TEXTOS as TEXTOS_DE_CUENTA,
)

ACCOUNT_WITHOUT_PASSWORD = "ACCOUNT_WITHOUT_PASSWORD"  # nosec B105 - an error code, not a password
REAUTHENTICATION_REQUIRED = "REAUTHENTICATION_REQUIRED"
ACCOUNT_HAS_PASSWORD = AccountHasPasswordError.error_code
INVALID_REAUTHENTICATION_CODE = InvalidReauthenticationCodeError.error_code
REAUTHENTICATION_NEEDS_VERIFIED_EMAIL = ReauthenticationNeedsVerifiedEmailError.error_code
REAUTHENTICATION_CODE_NOT_SENT = ReauthenticationCodeNotSentError.error_code
REAUTHENTICATION_EMAIL_UNREACHABLE = ReauthenticationEmailUnreachableError.error_code
TEXTOS_DE_LA_REAUTENTICACION = {
    CURRENT_PASSWORD_INCORRECT: TEXTOS_DE_CUENTA[CURRENT_PASSWORD_INCORRECT],
    ACCOUNT_WITHOUT_PASSWORD: "This account has no password. Confirm with the emailed code.",
    REAUTHENTICATION_REQUIRED: (
        "Confirm it is you first: with your current password, or with the code we email "
        "you if your account has no password."
    ),
    ACCOUNT_HAS_PASSWORD: "This account confirms with its password.",
    INVALID_REAUTHENTICATION_CODE: "The code is wrong, expired or no longer valid.",
    REAUTHENTICATION_NEEDS_VERIFIED_EMAIL: "Verify your email first.",
    REAUTHENTICATION_CODE_NOT_SENT: "We could not send the code. Please try again later.",
    REAUTHENTICATION_EMAIL_UNREACHABLE: (
        "Your account email is an Apple relay address and Apple is not forwarding it. "
        "Turn forwarding back on in your Apple ID settings, or set a password with "
        '"Forgot your password?".'
    ),
}
