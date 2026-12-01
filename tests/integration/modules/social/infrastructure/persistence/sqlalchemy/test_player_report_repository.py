"""
Tests de integracion del repositorio de denuncias (1 dic 2026).

  P1 guarda y lee una denuncia con su motivo, detalles y si se aviso
  P2 cuenta las de quien denuncia desde una hora, y solo las suyas
  P3 sabe si ya denuncio a ese jugador desde una hora con un aviso que salio o que sigue
     en curso (ni avisada ni fallida, de hace unos minutos); una fallida nunca cuenta
  P4 marca una como avisada
  P5 borrar la cuenta de quien denuncia, o del denunciado, se lleva sus denuncias (CASCADE)
  P6 el candado de quien denuncia no falla y se suelta con la transaccion
"""

from datetime import timedelta

import pytest
from sqlalchemy import text

from src.modules.social.domain.entities.player_report import PlayerReport
from src.modules.social.domain.value_objects.report_reason import ReportReason
from src.modules.social.infrastructure.persistence.sqlalchemy.player_report_repository import (
    SQLAlchemyPlayerReportRepository,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.infrastructure.persistence.sqlalchemy.user_repository import (
    SQLAlchemyUserRepository,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.integration

AHORA = ahora_utc_sin_zona()


async def _cuenta(db_session, email: str) -> User:
    user = User.create(
        first_name="Ana", last_name="Garcia", email_str=email, plain_password="ValidPassword123!"
    )
    await SQLAlchemyUserRepository(db_session).save(user)
    await db_session.commit()
    return user


async def _denuncia(db_session, quien: User, a: User, hace=timedelta(0), **datos) -> PlayerReport:
    report = PlayerReport.create(
        reporter_id=quien.id,
        reported_id=a.id,
        reason=datos.get("reason", ReportReason.OFFENSIVE_NAME),
        details=datos.get("details"),
        created_at=AHORA - hace,
        notice_skipped=bool(datos.get("callada")),
    )
    if datos.get("avisada"):
        report.mark_notified()
    if datos.get("fallida"):
        report.mark_notice_failed(AHORA)
    await SQLAlchemyPlayerReportRepository(db_session).add(report)
    await db_session.commit()
    return report


async def test_guardar_una_denuncia_la_lee_igual(db_session):
    """
    Given una denuncia guardada
    When se lee
    Then con su motivo, detalles y sin avisar
    """
    ana = await _cuenta(db_session, "rep-1@example.com")
    luis = await _cuenta(db_session, "rep-2@example.com")
    report = await _denuncia(
        db_session, ana, luis, reason=ReportReason.HARASSMENT, details="<b>texto</b>"
    )
    db_session.expunge_all()

    leida = await SQLAlchemyPlayerReportRepository(db_session).find_by_id(report.id)

    assert leida is not None
    assert (leida.reporter_id, leida.reported_id) == (ana.id, luis.id)
    assert leida.reason == ReportReason.HARASSMENT
    assert leida.details == "<b>texto</b>"
    assert leida.notified is False


async def test_contar_las_denuncias_desde_una_hora_solo_cuenta_las_suyas_y_recientes(db_session):
    """
    Given dos de Ana en las ultimas 24 h, una de hace dos dias y una de Luis
    When se cuentan las de Ana desde hace 24 h
    Then 2
    """
    ana = await _cuenta(db_session, "rep-3@example.com")
    luis = await _cuenta(db_session, "rep-4@example.com")
    pepe = await _cuenta(db_session, "rep-5@example.com")
    await _denuncia(db_session, ana, luis, hace=timedelta(hours=1))
    await _denuncia(db_session, ana, pepe, hace=timedelta(hours=23))
    await _denuncia(db_session, ana, pepe, hace=timedelta(days=2))
    await _denuncia(db_session, luis, ana)

    repo = SQLAlchemyPlayerReportRepository(db_session)

    assert await repo.count_by_reporter_since(ana.id, AHORA - timedelta(hours=24)) == 2


async def test_saber_si_ya_denuncio_con_aviso_o_en_curso_solo_cuenta_esas(db_session):
    """
    Given Ana denuncio a Luis hace 2 h (avisada), a Pepe hace 2 dias (avisada), a Rosa
          hace 1 h sin aviso, a Juan hace 1 minuto (su aviso aun saliendo) y a Eva hace 1
          minuto con el aviso FALLIDO, y a Sara hace 1 minuto callada a proposito
    When se pregunta desde hace 24 h, con lo de los ultimos 5 minutos en curso
    Then Luis si; Pepe no (fuera de plazo); Rosa no (ya no puede estar saliendo); Juan si
         (dos a la vez no mandan dos); Eva no (una fallida nunca calla); Sara no (una callada
         tampoco); Luis a Ana no
    """
    ana = await _cuenta(db_session, "rep-6@example.com")
    luis = await _cuenta(db_session, "rep-7@example.com")
    pepe = await _cuenta(db_session, "rep-8@example.com")
    rosa = await _cuenta(db_session, "rep-8b@example.com")
    juan = await _cuenta(db_session, "rep-8c@example.com")
    eva = await _cuenta(db_session, "rep-8d@example.com")
    sara = await _cuenta(db_session, "rep-8e@example.com")
    await _denuncia(db_session, ana, luis, hace=timedelta(hours=2), avisada=True)
    await _denuncia(db_session, ana, pepe, hace=timedelta(days=2), avisada=True)
    await _denuncia(db_session, ana, rosa, hace=timedelta(hours=1))
    await _denuncia(db_session, ana, juan, hace=timedelta(minutes=1))
    await _denuncia(db_session, ana, eva, hace=timedelta(minutes=1), fallida=True)
    await _denuncia(db_session, ana, sara, hace=timedelta(minutes=1), callada=True)
    repo = SQLAlchemyPlayerReportRepository(db_session)
    desde, en_curso = AHORA - timedelta(hours=24), AHORA - timedelta(minutes=5)

    def hay(a, b):
        return repo.exists_sent_or_pending_by_pair_since(a.id, b.id, desde, en_curso)

    assert await hay(ana, luis) is True
    assert await hay(ana, pepe) is False
    assert await hay(ana, rosa) is False
    assert await hay(ana, juan) is True
    assert await hay(ana, eva) is False
    assert await hay(ana, sara) is False
    assert await hay(luis, ana) is False


async def test_marcar_el_aviso_fallido_guarda_la_hora_del_fallo(db_session):
    """Given una denuncia / When su aviso falla / Then queda la hora del fallo en la BD."""
    ana = await _cuenta(db_session, "rep-9b@example.com")
    luis = await _cuenta(db_session, "rep-10b@example.com")
    report = await _denuncia(db_session, ana, luis)
    repo = SQLAlchemyPlayerReportRepository(db_session)

    await repo.mark_notice_failed(report.id, AHORA)
    await db_session.commit()
    db_session.expunge_all()

    leida = await repo.find_by_id(report.id)
    assert leida is not None and leida.notice_failed_at == AHORA and leida.notified is False


async def test_guardar_ya_con_detalles_limpios_los_lee_igual(db_session):
    """
    Given una denuncia cuyos detalles ya vienen limpios (el caso de uso quita el NUL)
    When se guarda con add_now
    Then se guarda y se lee igual
    """
    ana = await _cuenta(db_session, "rep-11b@example.com")
    luis = await _cuenta(db_session, "rep-12b@example.com")
    report = PlayerReport.create(
        reporter_id=ana.id, reported_id=luis.id, reason=ReportReason.OTHER, details="a b"
    )
    repo = SQLAlchemyPlayerReportRepository(db_session)

    await repo.add_now(report)
    await db_session.commit()
    db_session.expunge_all()

    assert (await repo.find_by_id(report.id)).details == "a b"


async def test_marcar_una_denuncia_avisada_la_deja_avisada(db_session):
    """Given una denuncia sin avisar / When se marca / Then queda avisada en la BD."""
    ana = await _cuenta(db_session, "rep-9@example.com")
    luis = await _cuenta(db_session, "rep-10@example.com")
    report = await _denuncia(db_session, ana, luis)
    repo = SQLAlchemyPlayerReportRepository(db_session)

    await repo.mark_notified(report.id)
    await db_session.commit()
    db_session.expunge_all()

    leida = await repo.find_by_id(report.id)
    assert leida is not None and leida.notified is True


@pytest.mark.parametrize("borrada", ["reporter", "reported"])
async def test_borrar_una_de_las_dos_cuentas_se_lleva_sus_denuncias(db_session, borrada):
    """
    Given una denuncia de Ana a Luis
    When se borra la cuenta de Ana (o la de Luis)
    Then la denuncia desaparece con ella (ON DELETE CASCADE en las dos claves)
    """
    ana = await _cuenta(db_session, f"rep-11-{borrada}@example.com")
    luis = await _cuenta(db_session, f"rep-12-{borrada}@example.com")
    report = await _denuncia(db_session, ana, luis)
    cuenta = ana if borrada == "reporter" else luis

    await db_session.execute(text("DELETE FROM users WHERE id = :id"), {"id": str(cuenta.id)})
    await db_session.commit()
    db_session.expunge_all()

    assert await SQLAlchemyPlayerReportRepository(db_session).find_by_id(report.id) is None


async def test_bloquear_a_quien_denuncia_dos_veces_seguidas_no_falla(db_session):
    """
    Given una transaccion
    When se bloquea a quien denuncia dos veces seguidas
    Then no falla
    """
    ana = await _cuenta(db_session, "rep-13@example.com")
    repo = SQLAlchemyPlayerReportRepository(db_session)

    await repo.lock_reporter(ana.id)
    await db_session.commit()
    await repo.lock_reporter(ana.id)
    await db_session.commit()
