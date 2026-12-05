"""
A quién le cambia el número del icono cuando una invitación deja de contar (ADR-063).

Una invitación por contestar cuenta en el número de su cuenta y, además, en el de la cuenta
que tenga **verificado** el correo al que se mandó (F-07, la regla del número). Al
responderla, retirarla o cerrarse, deja de contarles a los dos: el aviso silencioso (BADGE)
va a ambos, también al invitado solo por correo, que no tiene aviso en Actividad.
"""

from collections.abc import Iterable

from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.email import Email, InvalidEmailError
from src.modules.user.domain.value_objects.user_id import UserId


async def cuentas_verificadas(
    usuarios: UserRepositoryInterface, correos: Iterable[str]
) -> set[UserId]:
    """Las cuentas que tienen verificado alguno de esos correos, en una consulta."""
    validos: list[Email] = []
    for correo in sorted(set(correos)):
        try:
            validos.append(Email(correo))
        except InvalidEmailError:
            continue
    if not validos:
        return set()
    cuentas = await usuarios.find_by_emails(validos)
    return {c.id for c in cuentas if c.is_email_verified()}


async def invitados_de(
    invitaciones: Iterable[Invitation], usuarios: UserRepositoryInterface | None
) -> set[UserId]:
    """
    Los invitados de esas invitaciones: su cuenta y la que tiene verificado su correo. Sin
    el repositorio de usuarios, solo las cuentas.
    """
    lista = list(invitaciones)
    con_cuenta = {i.invitee_user_id for i in lista if i.invitee_user_id is not None}
    if usuarios is None:
        return con_cuenta
    return con_cuenta | await cuentas_verificadas(usuarios, (i.invitee_email for i in lista))
