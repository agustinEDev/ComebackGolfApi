"""
El enlace de invitación (ADR-066): uno por destino, del creador, y anulable.

| Caso | Situación                                  | Resultado                              |
|------|--------------------------------------------|----------------------------------------|
| D1   | Se crea                                    | Vivo, del creador, con su destino      |
| D2   | Se anula                                   | Deja de estar vivo, con su fecha       |
| D3   | Se anula dos veces                         | Se queda con la primera fecha          |
| D4   | Un id que no es un UUID                    | InvalidInviteLinkIdError               |
"""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.value_objects.invite_link_id import (
    InvalidInviteLinkIdError,
    InviteLinkId,
)
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.user.domain.value_objects.user_id import UserId

AHORA = datetime(2026, 12, 10, 9, 0, 0)


def _enlace() -> InviteLink:
    return InviteLink.create(InviteTargetKind.COMPETITION, uuid4(), UserId.generate(), AHORA)


def test_create_new_link_is_live_and_belongs_to_its_creator():
    """
    Given: un creador y un torneo
    When: se crea su enlace
    Then: está vivo, es suyo y apunta a ese torneo
    """
    creador = UserId.generate()
    torneo = uuid4()

    enlace = InviteLink.create(InviteTargetKind.COMPETITION, torneo, creador, AHORA)

    assert enlace.is_live
    assert enlace.is_created_by(creador)
    assert not enlace.is_created_by(UserId.generate())
    assert enlace.target_kind is InviteTargetKind.COMPETITION
    assert enlace.target_id == torneo
    assert enlace.created_at == AHORA
    assert enlace.revoked_at is None


def test_revoke_live_link_stops_being_live():
    """
    Given: un enlace vivo
    When: se anula
    Then: ya no está vivo y guarda cuándo
    """
    enlace = _enlace()

    enlace.revoke(AHORA + timedelta(minutes=5))

    assert not enlace.is_live
    assert enlace.revoked_at == AHORA + timedelta(minutes=5)


def test_revoke_twice_keeps_first_date():
    """
    Given: un enlace ya anulado
    When: se anula otra vez
    Then: conserva la fecha de la primera
    """
    enlace = _enlace()
    enlace.revoke(AHORA)

    enlace.revoke(AHORA + timedelta(days=1))

    assert enlace.revoked_at == AHORA


def test_link_id_from_bad_text_raises_error():
    """
    Given: un texto que no es un UUID
    When: se hace un id de enlace con él
    Then: InvalidInviteLinkIdError
    """
    with pytest.raises(InvalidInviteLinkIdError):
        InviteLinkId("no-es-un-uuid")
