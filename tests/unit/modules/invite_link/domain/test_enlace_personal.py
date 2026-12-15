"""
El enlace personal (ADR-067): el de un hueco de una partida, de un solo uso.

| Caso | Situación                                         | Resultado                              |
|------|---------------------------------------------------|----------------------------------------|
| EP1  | Se crea para un hueco                             | Vivo, personal, sin usar               |
| EP2  | Se usa                                            | Usado por quien entró, con su fecha    |
| EP3  | Se usa dos veces                                  | Se queda con el primero                |
| EP4  | Uno de grupo de una partida rápida (de antes)     | No está vivo: ya no hay de grupo       |
| EP5  | Uno de grupo de un torneo                         | Vivo, no personal                      |
"""

from datetime import datetime, timedelta
from uuid import uuid4

from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.user.domain.value_objects.user_id import UserId

AHORA = datetime(2026, 12, 14, 9, 0, 0)
QM = InviteTargetKind.QUICK_MATCH


def _personal() -> InviteLink:
    return InviteLink.create(QM, uuid4(), UserId.generate(), AHORA, personal_for=uuid4())


def test_personal_link_is_live_personal_and_unused():
    """EP1"""
    hueco = uuid4()

    enlace = InviteLink.create(QM, uuid4(), UserId.generate(), AHORA, personal_for=hueco)

    assert enlace.is_live
    assert enlace.is_personal
    assert enlace.personal_for == hueco
    assert enlace.used_at is None
    assert enlace.used_by is None
    assert not enlace.is_used


def test_using_it_records_who_and_when():
    """EP2"""
    enlace = _personal()
    juan = UserId.generate()

    enlace.mark_used(juan, AHORA + timedelta(minutes=3))

    assert enlace.is_used
    assert enlace.used_by == juan
    assert enlace.used_at == AHORA + timedelta(minutes=3)
    # Usado sigue vivo: el creador lo cambia por otro si no era él
    assert enlace.is_live


def test_using_it_twice_keeps_the_first():
    """EP3"""
    enlace = _personal()
    juan, luis = UserId.generate(), UserId.generate()
    enlace.mark_used(juan, AHORA)

    enlace.mark_used(luis, AHORA + timedelta(hours=1))

    assert (enlace.used_by, enlace.used_at) == (juan, AHORA)


def test_old_group_link_of_a_quick_match_is_not_live():
    """EP4"""
    enlace = InviteLink.create(QM, uuid4(), UserId.generate(), AHORA)

    assert not enlace.is_personal
    assert not enlace.is_live


def test_group_link_of_a_tournament_is_live_and_not_personal():
    """EP5"""
    enlace = InviteLink.create(InviteTargetKind.COMPETITION, uuid4(), UserId.generate(), AHORA)

    assert enlace.is_live
    assert not enlace.is_personal
    assert enlace.personal_for is None
