"""
Quien quitó o rechazó el organizador lo recuerda su inscripción (ADR-066).

| Caso | Situación                                           | Resultado                         |
|------|-----------------------------------------------------|-----------------------------------|
| Q1   | El organizador le quita o rechaza su solicitud       | Marcada                           |
| Q2   | Se retira él solo, o la solicitud se cierra sola     | Sin marca                         |
| Q3   | Vuelve él solo                                      | Sigue marcada                     |
| Q4   | El organizador le readmite                          | Sin marca                         |
"""

from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.user.domain.value_objects.user_id import UserId


def _directa() -> Enrollment:
    return Enrollment.direct_enroll(
        id=EnrollmentId.generate(),
        competition_id=CompetitionId.generate(),
        user_id=UserId.generate(),
    )


def _solicitud() -> Enrollment:
    return Enrollment.request(
        id=EnrollmentId.generate(),
        competition_id=CompetitionId.generate(),
        user_id=UserId.generate(),
    )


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
