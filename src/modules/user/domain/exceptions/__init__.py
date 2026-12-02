"""User Domain Exceptions."""

from .account_deactivated_exception import AccountDeactivatedException
from .account_deletion_exceptions import (
    AccountAnonymizedError,
    AccountHasPasswordError,
    AdminCannotDeleteOwnAccountError,
    ConfirmationMethodMismatchError,
    InvalidDeletionCodeError,
)
from .account_locked_exception import AccountLockedException
from .current_device_revocation_exception import CurrentDeviceRevocationException
from .email_change_exceptions import (
    EmailChangeEmailInUseError,
    EmailChangeExpiredError,
    EmailChangeInvalidError,
)
from .login_attempts_exceeded_exception import LoginAttemptsExceededException

__all__ = [
    "AccountAnonymizedError",
    "AccountDeactivatedException",
    "AccountHasPasswordError",
    "AccountLockedException",
    "AdminCannotDeleteOwnAccountError",
    "ConfirmationMethodMismatchError",
    "CurrentDeviceRevocationException",
    "EmailChangeEmailInUseError",
    "EmailChangeExpiredError",
    "EmailChangeInvalidError",
    "InvalidDeletionCodeError",
    "LoginAttemptsExceededException",
]
