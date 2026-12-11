"""
Quién entró por el enlace de invitación (ADR-066): la inscripción lo recuerda.

| Caso | Situación                                           | Resultado                         |
|------|-----------------------------------------------------|-----------------------------------|
| L1   | Inscripción directa por el enlace                   | Lleva el id del enlace            |
| L2   | Inscripción directa sin enlace                      | Sin enlace                        |
| L3   | Una solicitud se aprueba por el enlace              | Aprobada y con el enlace          |
| L4   | Una solicitud se aprueba sin enlace                 | Aprobada y sin enlace             |
| L5   | Una cerrada vuelve a entrar por otra vía            | Pierde el enlace de la vez pasada |
| L6   | Una cerrada vuelve a entrar por el enlace           | Lleva el enlace nuevo             |
"""

from uuid import uuid4

from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.user.domain.value_objects.user_id import UserId


def _directa(enlace=None) -> Enrollment:
    return Enrollment.direct_enroll(
        id=EnrollmentId.generate(),
        competition_id=CompetitionId.generate(),
        user_id=UserId.generate(),
        joined_via_link_id=enlace,
    )


def _solicitud() -> Enrollment:
    return Enrollment.request(
        id=EnrollmentId.generate(),
        competition_id=CompetitionId.generate(),
        user_id=UserId.generate(),
    )


def test_direct_enroll_through_link_keeps_link_id():
    """
    Given: un enlace
    When: alguien entra por él
    Then: su inscripción lleva el id del enlace
    """
    enlace = uuid4()

    assert _directa(enlace).joined_via_link_id == enlace


def test_direct_enroll_without_link_has_no_link():
    """
    Given: una inscripción directa normal
    When: se crea
    Then: no lleva enlace
    """
    assert _directa().joined_via_link_id is None


def test_approve_request_through_link_keeps_link_id():
    """
    Given: una solicitud pendiente
    When: se aprueba al entrar por el enlace
    Then: queda aprobada y con el enlace
    """
    solicitud = _solicitud()
    enlace = uuid4()

    solicitud.approve(via_link=enlace)

    assert solicitud.status is EnrollmentStatus.APPROVED
    assert solicitud.joined_via_link_id == enlace


def test_approve_request_without_link_has_no_link():
    """
    Given: una solicitud pendiente
    When: el organizador la aprueba
    Then: queda aprobada y sin enlace
    """
    solicitud = _solicitud()

    solicitud.approve()

    assert solicitud.joined_via_link_id is None


def test_closed_enrollment_back_another_way_loses_old_link():
    """
    Given: alguien que entró por un enlace y se retiró
    When: vuelve a entrar por otra vía
    Then: ya no figura como entrado por el enlace
    """
    inscripcion = _directa(uuid4())
    inscripcion.withdraw()

    inscripcion.volver_a_entrar(aprobada=True)

    assert inscripcion.joined_via_link_id is None


def test_closed_enrollment_back_through_link_keeps_new_link():
    """
    Given: una inscripción retirada
    When: vuelve a entrar por un enlace
    Then: lleva ese enlace
    """
    inscripcion = _directa()
    inscripcion.withdraw()
    enlace = uuid4()

    inscripcion.volver_a_entrar(aprobada=True, joined_via_link_id=enlace)

    assert inscripcion.joined_via_link_id == enlace


class TestQuitadoPorElOrganizador:
    """
    Quien quitó o rechazó el organizador no vuelve por el enlace (Agustín, 10 dic 2026):
    la inscripción lo recuerda hasta que vuelva a entrar por otra vía.
    """

    def test_removed_by_organizer_is_marked(self):
        """Given: un inscrito When: el organizador le quita Then: retirado y marcado"""
        inscripcion = _directa()

        inscripcion.quitar_por_el_organizador()

        assert inscripcion.status is EnrollmentStatus.WITHDRAWN
        assert inscripcion.removed_by_organizer

    def test_rejected_by_organizer_is_marked(self):
        """Given: una solicitud When: el organizador la rechaza Then: rechazada y marcada"""
        solicitud = _solicitud()

        solicitud.rechazar_por_el_organizador()

        assert solicitud.status is EnrollmentStatus.REJECTED
        assert solicitud.removed_by_organizer

    def test_self_withdrawal_and_automatic_reject_are_not_marked(self):
        """
        Given: un inscrito y una solicitud
        When: el jugador se retira, y la solicitud se cierra sola (reject sin más)
        Then: ninguna queda marcada
        """
        inscripcion, solicitud = _directa(), _solicitud()

        inscripcion.withdraw()
        solicitud.reject()

        assert not inscripcion.removed_by_organizer
        assert not solicitud.removed_by_organizer

    def test_coming_back_by_himself_keeps_mark(self):
        """
        Given: alguien quitado por el organizador
        When: vuelve a entrar él solo (pide plaza otra vez, o se apunta a una pública)
        Then: sigue marcado: solo le readmite el organizador
        """
        for aprobada in (False, True):
            inscripcion = _directa()
            inscripcion.quitar_por_el_organizador()

            inscripcion.volver_a_entrar(aprobada=aprobada)

            assert inscripcion.removed_by_organizer

    def test_organizer_readmitting_clears_mark(self):
        """
        Given: alguien rechazado que ha vuelto a pedir plaza
        When: el organizador le readmite (aprueba, le añade o acepta su invitación)
        Then: ya no está marcado
        """
        inscripcion = _solicitud()
        inscripcion.rechazar_por_el_organizador()
        inscripcion.volver_a_entrar(aprobada=False)

        inscripcion.readmitida_por_el_organizador()

        assert not inscripcion.removed_by_organizer


def test_request_through_link_marks_only_a_request_without_link():
    """
    Given: una solicitud sin enlace, otra con uno viejo (sustituido), otra con el mismo y
           una aprobada sin enlace
    When: se piden por el enlace nuevo
    Then: las dos primeras pasan al nuevo (decisión del dueño, 11 dic 2026); la del mismo y
          la aprobada, sin cambios
    """
    nuevo, viejo = uuid4(), uuid4()
    sin = Enrollment.request(EnrollmentId.generate(), CompetitionId(uuid4()), UserId(uuid4()))
    con = Enrollment.request(
        EnrollmentId.generate(), CompetitionId(uuid4()), UserId(uuid4()), joined_via_link_id=viejo
    )
    misma = Enrollment.request(
        EnrollmentId.generate(), CompetitionId(uuid4()), UserId(uuid4()), joined_via_link_id=nuevo
    )
    aprobada = Enrollment.request(EnrollmentId.generate(), CompetitionId(uuid4()), UserId(uuid4()))
    aprobada.approve()
    todas = (sin, con, misma, aprobada)

    cambiadas = [i.pedida_por_el_enlace(nuevo) for i in todas]

    assert [i.joined_via_link_id for i in todas] == [nuevo, nuevo, nuevo, None]
    assert cambiadas == [True, True, False, False]


def test_removing_notes_when_and_readmitting_clears_it():
    """
    Given: una inscripción aprobada
    When: el organizador la quita, y luego la readmite; otra, la rechaza
    Then: al quitarla o rechazarla queda cuándo; al readmitirla, se borra
    """
    quitada = Enrollment.direct_enroll(
        id=EnrollmentId.generate(), competition_id=CompetitionId(uuid4()), user_id=UserId(uuid4())
    )
    rechazada = Enrollment.request(EnrollmentId.generate(), CompetitionId(uuid4()), UserId(uuid4()))

    quitada.quitar_por_el_organizador()
    rechazada.rechazar_por_el_organizador()
    cuando = quitada.removed_at
    quitada.readmitida_por_el_organizador()

    assert cuando is not None and rechazada.removed_at is not None
    assert quitada.removed_at is None
