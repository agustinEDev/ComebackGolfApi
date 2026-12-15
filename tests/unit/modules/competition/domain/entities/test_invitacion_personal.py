"""
La invitación personal de un torneo (ADR-067): solo con el nombre, sin correo ni cuenta;
viaja como enlace personal y se ata a quien entra con él.

| Caso | Situación                                      | Resultado                               |
|------|------------------------------------------------|-----------------------------------------|
| I1   | Se crea con el nombre                          | Personal, pendiente, sin correo         |
| I2   | Sin correo y sin nombre (o solo espacios)      | ValueError                              |
| I3   | Nombre sucio / larguísimo                      | Se limpia / ValueError                  |
| I4   | La de siempre, con correo                      | No es personal; su nombre, ninguno      |
| I5   | Se ata a quien entra                           | Es para él; atarla a otro después,      |
|      |                                                | ValueError (quien la ata lo mira antes) |
| I8   | Se suelta                                      | Libre otra vez; aceptada o de otro, no  |
| I6   | Una con correo no se ata así                   | ValueError                              |
| I7   | Sin correo, no es para ningún correo           | `is_for_email` False                    |
"""

from uuid import uuid4

import pytest

from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.user.domain.value_objects.user_id import UserId


def _personal(nombre: str = "Juan Pérez") -> Invitation:
    return Invitation.create(
        id=InvitationId.generate(),
        competition_id=CompetitionId(uuid4()),
        inviter_id=UserId(uuid4()),
        invitee_email=None,
        invitee_name=nombre,
    )


def test_a_personal_invitation_has_only_a_name():
    """I1"""
    invitacion = _personal()

    assert invitacion.is_personal
    assert invitacion.invitee_email is None
    assert invitacion.invitee_name == "Juan Pérez"
    assert invitacion.is_pending()
    assert invitacion.invitee_user_id is None


@pytest.mark.parametrize("nombre", [None, "", "   "])
def test_without_email_nor_name_is_refused(nombre):
    """I2"""
    with pytest.raises(ValueError):
        Invitation.create(
            id=InvitationId.generate(),
            competition_id=CompetitionId(uuid4()),
            inviter_id=UserId(uuid4()),
            invitee_email=None,
            invitee_name=nombre,
        )


def test_the_name_is_cleaned_and_bounded():
    """I3"""
    assert _personal("  <b>Juan</b>   Pérez ").invitee_name == "Juan Pérez"
    with pytest.raises(ValueError):
        _personal("J" * 101)


def test_an_email_invitation_is_not_personal():
    """I4"""
    invitacion = Invitation.create(
        id=InvitationId.generate(),
        competition_id=CompetitionId(uuid4()),
        inviter_id=UserId(uuid4()),
        invitee_email="Juan@Example.com",
    )

    assert not invitacion.is_personal
    assert invitacion.invitee_email == "juan@example.com"
    assert invitacion.invitee_name is None


def test_it_binds_to_whoever_enters_and_then_to_nobody_else():
    """I5"""
    invitacion = _personal()
    juan, otro = UserId(uuid4()), UserId(uuid4())

    invitacion.bind_to(juan)
    invitacion.bind_to(juan)

    assert invitacion.is_for_user(juan)
    with pytest.raises(ValueError):
        invitacion.bind_to(otro)


def test_an_email_invitation_is_not_bound_this_way():
    """I6"""
    invitacion = Invitation.create(
        id=InvitationId.generate(),
        competition_id=CompetitionId(uuid4()),
        inviter_id=UserId(uuid4()),
        invitee_email="juan@example.com",
    )

    with pytest.raises(ValueError):
        invitacion.bind_to(UserId(uuid4()))


def test_without_email_it_is_for_no_email():
    """I7"""
    assert _personal().is_for_email("juan@example.com") is False


def test_unbinding_frees_it_but_not_an_accepted_one_nor_someone_elses():
    """I8"""
    juan, otro = UserId(uuid4()), UserId(uuid4())
    libre = _personal()
    libre.bind_to(juan)
    libre.unbind_from(otro)
    assert libre.is_for_user(juan)

    libre.unbind_from(juan)

    assert libre.invitee_user_id is None
    aceptada = _personal()
    aceptada.bind_to(juan)
    aceptada.accept(respondida_por=juan)
    aceptada.unbind_from(juan)
    assert aceptada.is_for_user(juan)
