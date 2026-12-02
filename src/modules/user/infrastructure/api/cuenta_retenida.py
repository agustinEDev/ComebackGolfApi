"""
La respuesta 409 de un borrado de cuenta rechazado (2 dic 2026, ADR-059): la misma en el
borrado propio y en el del administrador.

`error_code` ACCOUNT_IN_ACTIVE_COMPETITION, un texto fijo y `blocking`: lo que la retiene,
para que la app le diga al usuario qué tiene que terminar o dejar antes.
"""

from fastapi import status
from fastapi.responses import JSONResponse

from src.modules.user.application.dto.account_deletion_dto import AccountBlockerDTO
from src.modules.user.application.exceptions import AccountInActiveCompetitionError
from src.modules.user.domain.exceptions import (
    AccountAnonymizedError,
)
from src.shared.infrastructure.api.respuesta_con_codigo import respuesta_con_codigo

TEXTOS_DE_LA_CUENTA_BORRADA = {
    AccountInActiveCompetitionError.error_code: (
        "The account is still in a tournament or quick match in play. Finish it or leave "
        "it, then try again."
    ),
    AccountAnonymizedError.error_code: (
        "This account was deleted: it cannot be reactivated or edited."
    ),
}


def cuenta_retenida(error: AccountInActiveCompetitionError) -> JSONResponse:
    """El 409 con la lista de lo que la retiene."""
    return respuesta_con_codigo(
        status.HTTP_409_CONFLICT,
        TEXTOS_DE_LA_CUENTA_BORRADA,
        AccountInActiveCompetitionError.error_code,
        blocking=[AccountBlockerDTO.de(b).model_dump() for b in error.blocking],
    )


def cuenta_anonimizada() -> JSONResponse:
    """El 409 de una cuenta borrada que se intenta reactivar o editar."""
    return respuesta_con_codigo(
        status.HTTP_409_CONFLICT,
        TEXTOS_DE_LA_CUENTA_BORRADA,
        AccountAnonymizedError.error_code,
    )
