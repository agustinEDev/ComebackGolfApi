"""
Los rechazos del módulo de usuarios que decide la capa de aplicación.

Llevan su `error_code`: la ruta responde con un texto fijo por código, nunca con el
mensaje de la excepción (BE #562), y la app lo traduce.
"""

from collections.abc import Sequence

from src.modules.user.domain.value_objects.account_blocker import AccountBlocker


class AccountInActiveCompetitionError(Exception):
    """
    La cuenta está en algo que sigue en juego y no se puede borrar todavía (2 dic 2026,
    ADR-059): un torneo sin terminar ni cancelar en el que está inscrito, que organiza o
    capitanea, o una partida rápida sin terminar. `blocking` dice qué, para que la app se
    lo cuente al usuario.
    """

    error_code = "ACCOUNT_IN_ACTIVE_COMPETITION"

    def __init__(self, blocking: Sequence[AccountBlocker]):
        self.blocking = tuple(blocking)
        super().__init__(f"The account is in {len(self.blocking)} thing(s) still in play")
