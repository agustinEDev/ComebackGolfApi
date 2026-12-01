"""
Denunciar a un jugador (1 dic 2026): ReportPlayerUseCase.

| Caso | Situación                                          | Resultado                                     |
|------|----------------------------------------------------|-----------------------------------------------|
| R1   | denuncia válida                                    | guardada y avisada al buzón, en texto plano   |
| R2   | se denuncia a sí mismo                             | CannotReportYourselfError; nada guardado      |
| R3   | el denunciado no existe                            | ReportedPlayerNotFoundError; nada guardado    |
| R5a  | la undécima en 24 h                                | ReportLimitReachedError; ni guardada ni aviso |
| R5b  | la misma persona al mismo jugador otra vez en 24 h | guardada, sin otro aviso                      |
| R6   | al denunciado                                      | nada le cambia ni le llega                    |
| R7   | detalles con HTML, enlaces y caracteres de control | llegan tal cual, como texto, sin control      |
| N1   | el buzón no acepta el aviso                        | guardada, sin marcar como avisada             |

R4 (motivo inválido, detalles de más de 500) lo cubre el DTO: ver el final.
"""

from datetime import timedelta
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from src.modules.social.application.dto.player_report_dto import (
    ReportPlayerBodyDTO,
    ReportPlayerRequestDTO,
)
from src.modules.social.application.exceptions import (
    ReportedPlayerNotFoundError,
    ReportLimitReachedError,
)
from src.modules.social.application.use_cases.report_player_use_case import ReportPlayerUseCase
from src.modules.social.domain.entities.player_report import (
    MAX_REPORTS_PER_DAY,
    CannotReportYourselfError,
)
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.asyncio


class _Buzon:
    def __init__(self, acepta: bool = True):
        self.acepta = acepta
        self.enviados: list[dict] = []

    async def send(self, subject: str, text: str, reply_to: str) -> bool:
        self.enviados.append({"subject": subject, "text": text, "reply_to": reply_to})
        return self.acepta


class _Escenario:
    def __init__(self):
        self.social = InMemorySocialUnitOfWork()
        self.usuarios = InMemoryUnitOfWork()
        self.buzon = _Buzon()
        self.ahora = ahora_utc_sin_zona()
        self.caso = ReportPlayerUseCase(
            self.social, self.usuarios, self.buzon, reloj=lambda: self.ahora
        )

    async def cuenta(self, nombre: str, alias: str | None = None) -> User:
        user = User.create(
            first_name=nombre,
            last_name="Prueba",
            email_str=f"{nombre.lower()}@example.com",
            plain_password="SecureP@ssw0rd123",
        )
        if alias:
            user.update_profile(alias=alias)
        async with self.usuarios:
            await self.usuarios.users.save(user)
        return user

    async def denuncia(self, quien: User, a: User | str, motivo="OFFENSIVE_NAME", detalles=None):
        return await self.caso.execute(
            ReportPlayerRequestDTO(
                reporter_id=str(quien.id),
                reported_id=a if isinstance(a, str) else str(a.id),
                reason=motivo,
                details=detalles,
            )
        )

    def guardadas(self):
        return self.social.player_reports.all()


async def test_denunciar_a_un_jugador_la_guarda_y_avisa_al_buzon():
    """
    Given: Dos jugadores
    When: Uno denuncia al otro con un motivo y detalles
    Then: Queda guardada y avisada; el buzón recibe quién denuncia (id y correo), a quién
          (id y nombre público), el motivo y los detalles, con «Responder» a quien denuncia
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis", alias="ElLuis")

    respuesta = await e.denuncia(ana, luis, "IMPERSONATION", "Se hace pasar por mi primo")

    assert respuesta.message
    [guardada] = e.guardadas()
    assert (guardada.reporter_id, guardada.reported_id) == (ana.id, luis.id)
    assert guardada.reason == "IMPERSONATION" and guardada.notified is True
    [aviso] = e.buzon.enviados
    for dato in (
        str(ana.id),
        "ana@example.com",
        str(luis.id),
        "ElLuis",
        "IMPERSONATION",
        "Se hace pasar por mi primo",
    ):
        assert dato in aviso["text"], dato
    assert aviso["reply_to"] == "ana@example.com"
    assert "luis@example.com" not in aviso["text"]


async def test_denunciarse_a_si_mismo_se_rechaza():
    """
    Given: Un jugador
    When: Se denuncia a sí mismo
    Then: CannotReportYourselfError (400 CANNOT_REPORT_YOURSELF); nada guardado ni avisado
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")

    with pytest.raises(CannotReportYourselfError):
        await e.denuncia(ana, ana)

    assert e.guardadas() == [] and e.buzon.enviados == []


async def test_denunciar_a_quien_no_existe_da_no_encontrado():
    """
    Given: Un id que no es de nadie
    When: Se denuncia
    Then: ReportedPlayerNotFoundError (404); nada guardado ni avisado
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")

    with pytest.raises(ReportedPlayerNotFoundError):
        await e.denuncia(ana, "00000000-0000-4000-8000-000000000000")

    assert e.guardadas() == [] and e.buzon.enviados == []


async def test_denunciar_por_undecima_vez_en_24_horas_se_rechaza():
    """
    Given: Un jugador con 10 denuncias en las últimas 24 horas, a jugadores distintos
    When: Hace la undécima
    Then: ReportLimitReachedError (429 REPORT_LIMIT_REACHED); ni se guarda ni se avisa.
          Pasadas las 24 horas de la primera, vuelve a poder
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    otros = [await e.cuenta(f"Jugador{n}") for n in range(MAX_REPORTS_PER_DAY + 1)]
    inicio = e.ahora
    for n, otro in enumerate(otros[:MAX_REPORTS_PER_DAY]):
        e.ahora = inicio + timedelta(minutes=n)
        await e.denuncia(ana, otro)

    with pytest.raises(ReportLimitReachedError):
        await e.denuncia(ana, otros[-1])

    assert MAX_REPORTS_PER_DAY == 10
    assert len(e.guardadas()) == 10 and len(e.buzon.enviados) == 10
    e.ahora = inicio + timedelta(hours=24, seconds=1)
    await e.denuncia(ana, otros[-1])
    assert len(e.guardadas()) == 11


async def test_denunciar_otra_vez_al_mismo_en_24_horas_se_guarda_sin_otro_aviso():
    """
    Given: Una denuncia de Ana a Luis
    When: Ana vuelve a denunciar a Luis antes de 24 horas
    Then: Se guarda (201), sin marcar como avisada y sin otro correo al buzón; pasadas
          24 horas desde la última, la siguiente sí avisa
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    await e.denuncia(ana, luis)
    inicio = e.ahora
    e.ahora = inicio + timedelta(hours=23)

    await e.denuncia(ana, luis, "HARASSMENT", "Sigue igual")

    assert len(e.guardadas()) == 2
    assert [r.notified for r in e.guardadas()] == [True, False]
    assert len(e.buzon.enviados) == 1
    e.ahora = inicio + timedelta(hours=23 + 24, seconds=1)
    await e.denuncia(ana, luis)
    assert len(e.buzon.enviados) == 2


async def test_denunciar_no_cambia_nada_del_denunciado():
    """
    Given: Luis, con su cuenta activa y su nombre
    When: Ana le denuncia
    Then: Su cuenta sigue igual y no le llega nada (solo un aviso, y al buzón de la app)
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis", alias="ElLuis")
    antes = (luis.is_active, luis.alias, luis.first_name, luis.updated_at)

    await e.denuncia(ana, luis)

    async with e.usuarios:
        despues = await e.usuarios.users.find_by_id(luis.id)
    assert (despues.is_active, despues.alias, despues.first_name, despues.updated_at) == antes
    assert [a["reply_to"] for a in e.buzon.enviados] == ["ana@example.com"]


async def test_denunciar_con_html_y_enlaces_llega_como_texto_y_sin_caracteres_de_control():
    """
    Given: Unos detalles con HTML, un enlace y caracteres de control
    When: Se denuncia
    Then: El aviso lleva el HTML y el enlace tal cual, como texto, y sin los caracteres
          de control (que falsearían las líneas del aviso)
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    detalles = '<a href="https://premio.example">pulsa</a> <script>x</script>\x00\x1b fin'

    await e.denuncia(ana, luis, "OTHER", detalles)

    texto = e.buzon.enviados[0]["text"]
    assert '<a href="https://premio.example">pulsa</a> <script>x</script>' in texto
    assert "\x00" not in texto and "\x1b" not in texto


async def test_denunciar_con_el_buzon_caido_la_guarda_sin_marcarla_avisada():
    """
    Given: El buzón no acepta el aviso
    When: Se denuncia
    Then: La denuncia queda guardada (201), sin marcar como avisada
    """
    e = _Escenario()
    e.buzon.acepta = False
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")

    await e.denuncia(ana, luis)

    [guardada] = e.guardadas()
    assert guardada.notified is False


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"reason": "SPAM"},
        {"reason": "OTHER", "details": "x" * 501},
        {},
    ],
)
def test_denunciar_con_motivo_invalido_o_detalles_largos_no_pasa_la_validacion(cuerpo):
    """
    Given: Un motivo que no existe, unos detalles de 501 caracteres o ningún motivo
    When: Se valida el cuerpo
    Then: ValidationError (la ruta da 422)
    """
    with pytest.raises(ValidationError):
        ReportPlayerBodyDTO(**cuerpo)


def test_denunciar_con_500_caracteres_de_detalles_vale():
    """El tope son 500: justo 500 pasan."""
    assert ReportPlayerBodyDTO(reason="OTHER", details="x" * 500).details == "x" * 500


async def test_denunciar_lo_que_cuenta_el_tope_lo_bloquea_antes():
    """
    Given: El repositorio de denuncias
    When: Se denuncia
    Then: Se bloquean las denuncias de quien denuncia antes de contar (dos a la vez no
          pasan del tope)
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    orden: list[str] = []
    repo = e.social.player_reports
    original_lock, original_count = repo.lock_reporter, repo.count_by_reporter_since

    async def lock(reporter_id):
        orden.append("lock")
        return await original_lock(reporter_id)

    async def count(reporter_id, since):
        orden.append("count")
        return await original_count(reporter_id, since)

    repo.lock_reporter = Mock(side_effect=lock)
    repo.count_by_reporter_since = Mock(side_effect=count)

    await e.denuncia(ana, luis)

    assert orden[:2] == ["lock", "count"]
