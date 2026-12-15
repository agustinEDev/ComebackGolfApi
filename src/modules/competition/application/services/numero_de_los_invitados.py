"""
A quién le cambia el número del icono cuando una invitación deja de contar (ADR-063).

Una invitación por contestar cuenta en el número de su cuenta y, además, en el de la cuenta
que tenga **verificado** el correo al que se mandó (F-07, la regla del número). Al
responderla, retirarla o cerrarse, deja de contarles a los dos: el aviso silencioso (BADGE)
va a ambos, también al invitado solo por correo, que no tiene aviso en Actividad.
"""

from collections.abc import Iterable

from src.modules.competition.application.services.numero_del_icono import numeros_de
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.aviso_push import AvisoPush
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
    invitaciones: Iterable[Invitation], usuarios: UserRepositoryInterface
) -> set[UserId]:
    """Los invitados de esas invitaciones: su cuenta y la que tiene verificado su correo."""
    lista = list(invitaciones)
    con_cuenta = {i.invitee_user_id for i in lista if i.invitee_user_id is not None}
    # Una personal no lleva correo (ADR-067): cuenta por su cuenta, si ya la tiene
    correos = (i.invitee_email for i in lista if i.invitee_email is not None)
    return con_cuenta | await cuentas_verificadas(usuarios, correos)


def las_que_contaban(
    cerradas: Iterable[Invitation], esperaban: Iterable[Invitation] = ()
) -> list[Invitation]:
    """
    De las que se acaban de cerrar, las que contaban en el número: estaban pendientes y sin
    caducar. Las que esperaban a que se reabriera (`esperaban`, ON_HOLD) no contaban, y una
    que caducó por la hora ya había dejado de contar.
    """
    en_espera = {i.id for i in esperaban}
    return [
        i for i in cerradas if i.id not in en_espera and i.status is not InvitationStatus.EXPIRED
    ]


async def numeros_de_los_invitados(
    invitaciones: Iterable[Invitation],
    usuarios: UserRepositoryInterface,
    tambien: Iterable[UserId] = (),
) -> list[AvisoPush]:
    """Un BADGE por invitado de esas invitaciones (cuenta y correo verificado) y `tambien`."""
    return numeros_de(await invitados_de(invitaciones, usuarios) | set(tambien))
