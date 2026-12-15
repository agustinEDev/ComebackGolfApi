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
| I9   | Se suelta una que caducó o se quedó sin plaza  | Libre otra vez (si vuelve, no es suya)  |
|      | mientras estaba atada                          |                                         |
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


def test_create_personal_only_name_pending_without_email():
    """
    I1. Given solo el nombre «Juan Pérez»
    When: se crea la invitación
    Then: personal, pendiente y sin correo ni cuenta
    """
    invitacion = _personal()

    assert invitacion.is_personal
    assert invitacion.invitee_email is None
    assert invitacion.invitee_name == "Juan Pérez"
    assert invitacion.is_pending()
    assert invitacion.invitee_user_id is None


@pytest.mark.parametrize("nombre", [None, "", "   "])
def test_create_without_email_nor_name_raises(nombre):
    """
    I2. Given ni correo ni nombre (o solo espacios)
    When: se crea la invitación
    Then: ValueError
    """
    with pytest.raises(ValueError):
        Invitation.create(
            id=InvitationId.generate(),
            competition_id=CompetitionId(uuid4()),
            inviter_id=UserId(uuid4()),
            invitee_email=None,
            invitee_name=nombre,
        )


def test_create_dirty_or_long_name_cleaned_or_raises():
    """
    I3. Given un nombre con etiquetas y espacios, o larguísimo
    When: se crea la invitación
    Then: se limpia; el larguísimo, ValueError
    """
    assert _personal("  <b>Juan</b>   Pérez ").invitee_name == "Juan Pérez"
    with pytest.raises(ValueError):
        _personal("J" * 101)


def test_create_with_email_not_personal():
    """
    I4. Given una invitación de siempre, con correo
    When: se crea
    Then: no es personal y no tiene nombre
    """
    invitacion = Invitation.create(
        id=InvitationId.generate(),
        competition_id=CompetitionId(uuid4()),
        inviter_id=UserId(uuid4()),
        invitee_email="Juan@Example.com",
    )

    assert not invitacion.is_personal
    assert invitacion.invitee_email == "juan@example.com"
    assert invitacion.invitee_name is None


def test_bind_to_whoever_enters_then_another_raises():
    """
    I5. Given una invitación personal libre
    When: se ata a Juan y luego a Bea
    Then: es de Juan; atarla a Bea, ValueError
    """
    invitacion = _personal()
    juan, otro = UserId(uuid4()), UserId(uuid4())

    invitacion.bind_to(juan)
    invitacion.bind_to(juan)

    assert invitacion.is_for_user(juan)
    with pytest.raises(ValueError):
        invitacion.bind_to(otro)


def test_bind_email_invitation_raises():
    """
    I6. Given una invitación con correo
    When: se intenta atar a alguien
    Then: ValueError
    """
    invitacion = Invitation.create(
        id=InvitationId.generate(),
        competition_id=CompetitionId(uuid4()),
        inviter_id=UserId(uuid4()),
        invitee_email="juan@example.com",
    )

    with pytest.raises(ValueError):
        invitacion.bind_to(UserId(uuid4()))


def test_is_for_email_without_email_false():
    """
    I7. Given una invitación personal, sin correo
    When: se mira si es para un correo
    Then: False
    """
    assert _personal().is_for_email("juan@example.com") is False


def test_unbind_open_frees_accepted_or_other_kept():
    """
    I8. Given una personal atada a Juan, una aceptada y una de otro
    When: se suelta de Juan
    Then: la atada queda libre; la aceptada y la de otro, igual
    """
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


@pytest.mark.parametrize("cierre", ["caducada", "sin_plaza"])
def test_unbind_expired_or_no_room_frees(cierre):
    """
    I9. Given una personal atada a Juan que, entre medias, caducó o se quedó sin plaza
    When: se suelta de Juan
    Then: queda libre: si vuelve (reabrir), no es de Juan
    """
    from datetime import timedelta

    juan = UserId(uuid4())
    invitacion = _personal()
    invitacion.bind_to(juan)
    if cierre == "caducada":
        invitacion._expires_at = invitacion.created_at - timedelta(minutes=1)
        invitacion.check_expiration()
    else:
        invitacion.reject_for_no_room()

    invitacion.unbind_from(juan)

    assert invitacion.invitee_user_id is None
