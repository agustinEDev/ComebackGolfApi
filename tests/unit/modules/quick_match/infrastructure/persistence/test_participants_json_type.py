"""El JSONB de participantes guarda y lee el hándicap fijado al empezar (BE #514)."""

from uuid import uuid4

from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.infrastructure.persistence.mappers.quick_match_mapper import (
    QuickMatchParticipantsJsonType,
)
from src.modules.user.domain.value_objects.user_id import UserId
from tests.unit.modules.quick_match.conftest import por_el_enlace

TIPO = QuickMatchParticipantsJsonType()


def _ida_y_vuelta(participante):
    """Guarda y vuelve a leer un participante por el JSONB."""
    return TIPO.process_result_value(TIPO.process_bind_param([participante], None), None)[0]


def test_el_indice_fijado_sobrevive_al_guardado():
    """Given fijado a 18,5 When se guarda y se lee Then sigue fijado a 18,5."""
    fijado = QuickMatchParticipant.for_user(UserId(uuid4())).frozen_with(18.5)

    leido = _ida_y_vuelta(fijado)

    assert leido.handicap_frozen is True
    assert leido.effective_handicap(profile_handicap=30.0) == 18.5


def test_empezar_sin_handicap_tambien_queda_fijado():
    """Given fijado sin hándicap When se guarda y se lee Then sigue fijado, sin hándicap."""
    fijado = QuickMatchParticipant.for_user(UserId(uuid4())).frozen_with(None)

    leido = _ida_y_vuelta(fijado)

    assert leido.handicap_frozen is True
    assert leido.effective_handicap(profile_handicap=30.0) is None


def test_una_partida_guardada_antes_del_cambio_se_lee_sin_fijar():
    """El JSON viejo no trae las claves: sigue mirando el perfil, como hasta ahora."""
    viejo = [
        {
            "participant_id": str(uuid4()),
            "user_id": str(uuid4()),
            "first_name": None,
            "last_name": None,
            "handicap": None,
            "custom_handicap": None,
            "team": None,
            "tee_color": "YELLOW",
            "tee_gender": "MALE",
        }
    ]

    leido = TIPO.process_result_value(viejo, None)[0]

    assert leido.handicap_frozen is False
    assert leido.effective_handicap(profile_handicap=30.0) == 30.0


def test_store_participant_joined_through_link_keeps_link_id():
    """
    Given: un participante que entró por el enlace de invitación (ADR-066)
    When: se guarda y se lee
    Then: conserva el id del enlace; uno sin enlace sigue sin él
    """
    enlace = uuid4()
    por_enlace = por_el_enlace(UserId(uuid4()), enlace)
    sin_enlace = QuickMatchParticipant.for_user(UserId(uuid4()))

    assert _ida_y_vuelta(por_enlace).joined_via_link_id == enlace
    assert _ida_y_vuelta(sin_enlace).joined_via_link_id is None


def test_old_rows_without_slot_keys_read_as_plain_participants():
    """
    Given: un invitado y un registrado guardados antes de los huecos (sin sus claves)
    When: se leen
    Then: ni hueco ni ocupado: como siempre (ADR-066)
    """
    filas = [
        {
            "participant_id": str(uuid4()),
            "user_id": None,
            "first_name": "Ana",
            "last_name": "Gil",
            "handicap": 12.0,
        },
        {"participant_id": str(uuid4()), "user_id": str(uuid4())},
    ]

    invitado, registrado = TIPO.process_result_value(filas, None)

    assert (invitado.reserved_for_link, invitado.claimed_slot) == (False, None)
    assert (registrado.reserved_for_link, registrado.claimed_slot) == (False, None)


def test_open_and_claimed_slots_survive_the_round_trip():
    """
    Given: un hueco «Juan» sin apellido, y el hueco «Luis Gil» ocupado por una cuenta
    When: se guardan y se leen
    Then: los dos tal cual (ADR-066)
    """
    hueco = QuickMatchParticipant.for_guest("Juan", None, handicap=18.4, reserved_for_link=True)
    otro = QuickMatchParticipant.for_guest("Luis", "Gil", handicap=9.0, reserved_for_link=True)
    ocupado = otro.claimed_by(UserId(uuid4()), uuid4(), keep_handicap=False)

    leido_hueco, leido_ocupado = TIPO.process_result_value(
        TIPO.process_bind_param([hueco, ocupado], None), None
    )

    assert (leido_hueco.is_open_slot, leido_hueco.last_name) == (True, None)
    assert leido_ocupado.claimed_slot == ocupado.claimed_slot
    assert leido_ocupado.claimed_slot.slot_id == otro.participant_id


def test_claimed_slot_without_surname_or_handicap_keys_reads_them_as_none():
    """
    Given: un hueco ocupado guardado sin las claves opcionales (apellido, hándicap)
    When: se lee
    Then: los dos, None; como el resto del mapeo, lo opcional con `.get` (ADR-066)
    """
    fila = {
        "participant_id": str(uuid4()),
        "user_id": str(uuid4()),
        "claimed_slot": {"slot_id": str(uuid4()), "first_name": "Juan"},
    }

    (leido,) = TIPO.process_result_value([fila], None)

    assert leido.claimed_slot.name == "Juan"
    assert (leido.claimed_slot.last_name, leido.claimed_slot.handicap) == (None, None)


def test_claimed_at_and_released_claim_round_trip():
    """
    Given un hueco ocupado (con su hora) y uno liberado (quién, cuándo y si se anotaba)
    When se guardan y se leen por el JSONB (ADR-066)
    Then vuelven igual
    """
    from datetime import datetime

    from src.modules.quick_match.domain.value_objects.quick_match_participant import (
        ReleasedClaim,
    )

    ocupado_en = datetime(2026, 12, 12, 10, 30, 15, 123456)
    hueco = QuickMatchParticipant.for_guest("Juan", "Pérez", handicap=18.4, reserved_for_link=True)
    juan = UserId(uuid4())
    ocupado = hueco.claimed_by(juan, uuid4(), keep_handicap=True, claimed_at=ocupado_en)
    liberado = ocupado.released(datetime(2026, 12, 12, 11, 0), was_scorer=True)

    assert _ida_y_vuelta(ocupado).claimed_slot.claimed_at == ocupado_en
    # Y la última liberación de antes, si lo ocupa otra cuenta después
    otra = liberado.claimed_by(UserId(uuid4()), uuid4(), keep_handicap=True, claimed_at=ocupado_en)
    assert _ida_y_vuelta(otra).claimed_slot.released_before == datetime(2026, 12, 12, 11, 0)
    assert _ida_y_vuelta(ocupado).claimed_slot.released_before is None
    assert _ida_y_vuelta(liberado).released_claim == ReleasedClaim(
        juan, datetime(2026, 12, 12, 11, 0), True, claimed_at=ocupado_en, max_hole=None
    )
    # Con el último hoyo anotado al ocupar y al liberar (ADR-066)
    anota = QuickMatchParticipant.for_user(UserId(uuid4())).participant_id
    con_hoyo = hueco.claimed_by(
        juan, uuid4(), keep_handicap=True, claimed_at=ocupado_en, max_hole=4, covered_by=anota
    )
    assert _ida_y_vuelta(con_hoyo).claimed_slot.max_hole == 4
    assert _ida_y_vuelta(con_hoyo).claimed_slot.covered_by == anota
    suelto = con_hoyo.released(datetime(2026, 12, 12, 11, 0), was_scorer=True, max_hole=7)
    assert _ida_y_vuelta(suelto).released_claim.max_hole == 7


def test_old_rows_without_claimed_at_nor_released_claim_still_read():
    """El JSON de antes no trae `claimed_at` ni `released_claim`: se leen como ausentes."""
    viejo = [
        {
            "participant_id": str(uuid4()),
            "user_id": str(uuid4()),
            "first_name": None,
            "last_name": None,
            "handicap": None,
            "custom_handicap": None,
            "team": None,
            "tee_color": "YELLOW",
            "tee_gender": "MALE",
            "claimed_slot": {
                "slot_id": str(uuid4()),
                "first_name": "Juan",
                "last_name": None,
                "handicap": 18.4,
            },
        },
        {
            "participant_id": str(uuid4()),
            "user_id": None,
            "first_name": "Rosa",
            "last_name": None,
            "handicap": 10.0,
            "custom_handicap": None,
            "team": None,
            "tee_color": None,
            "tee_gender": None,
            "reserved_for_link": True,
            "released_claim": {"user_id": str(uuid4()), "released_at": "2026-12-12T11:00:00"},
        },
    ]

    ocupado, liberado = TIPO.process_result_value(viejo, None)

    assert ocupado.claimed_slot.claimed_at is None
    assert ocupado.claimed_slot.covered_by is None
    assert ocupado.released_claim is None
    # Uno de antes de guardar si se anotaba: no se anotaba (su cola no entra)
    assert liberado.released_claim.was_scorer is False
    assert ocupado.claimed_slot.tee_color is None and ocupado.claimed_slot.tee_gender is None
    # Sin la marca propia (ADR-067): no; uno liberado de antes sigue contando por `released_claim`
    assert ocupado.freed_after_claim is False and liberado.freed_after_claim is False
    assert liberado.quedo_libre_tras_ocuparse


def test_the_slot_tee_survives_the_save_and_comes_back_on_release():
    """
    Given un hueco con barra blanca que ocupa Juan (ADR-067: la barra es fija)
    When se guarda y se lee, y luego se libera
    Then Juan juega con la blanca, el hueco la recuerda y al liberarle vuelve la blanca
    """
    from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
    from src.shared.domain.value_objects.gender import Gender

    hueco = QuickMatchParticipant.for_guest(
        "Juan", None, tee_color=TeeColor.WHITE, tee_gender=Gender.MALE, reserved_for_link=True
    )
    ocupado = hueco.claimed_by(UserId(uuid4()), uuid4(), keep_handicap=False)

    leido = _ida_y_vuelta(ocupado)

    assert (leido.tee_color, leido.tee_gender) == (TeeColor.WHITE, Gender.MALE)
    assert (leido.claimed_slot.tee_color, leido.claimed_slot.tee_gender) == (
        TeeColor.WHITE,
        Gender.MALE,
    )
    vuelve = leido.released()
    assert (vuelve.tee_color, vuelve.tee_gender) == (TeeColor.WHITE, Gender.MALE)


def test_prepared_slot_survives_the_save():
    """
    Given un sitio de WhatsApp preparado, sin nombre ni barra (ADR-067), y uno guardado antes
    (sin la clave)
    When se guarda y se lee
    Then sigue preparado; el de antes, no
    """
    sitio = QuickMatchParticipant.prepared_slot(ParticipantId(uuid4()), team="A")

    leido = _ida_y_vuelta(sitio)
    viejo = TIPO.process_bind_param([sitio], None)
    del viejo[0]["prepared"]
    viejo[0]["first_name"] = "Juan"

    assert leido.prepared and leido.reserved_for_link and leido.team == "A"
    assert leido.first_name is None
    assert TIPO.process_result_value(viejo, None)[0].prepared is False


def test_freed_after_claim_round_trip():
    """
    Given un hueco que alguien ocupó y volvió a quedar libre (sin «Liberar»)
    When se guarda y se lee por el JSONB (ADR-067)
    Then conserva la marca de libre tras ocuparse
    """
    hueco = QuickMatchParticipant.for_guest("Juan", "Pérez", reserved_for_link=True)
    libre = hueco.claimed_by(UserId(uuid4()), uuid4(), keep_handicap=False).released()

    leido = _ida_y_vuelta(libre)

    assert leido.freed_after_claim is True and leido.released_claim is None
    assert _ida_y_vuelta(hueco).freed_after_claim is False
