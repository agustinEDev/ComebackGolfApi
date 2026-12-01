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
| N2   | otra al mismo tras un aviso que no salió           | esta sí avisa (solo cuenta la avisada)        |
| N3   | otra al mismo mientras el aviso anterior sale      | sin otro aviso (dos a la vez, un aviso)       |
| R3e  | una cuenta se borra antes de guardar (clave ajena) | 404 o 401, nunca 500                          |
| N4   | otra al mismo a los 2 min de un aviso que FALLÓ    | esta avisa: una fallida nunca calla           |
| R9   | detalles con NUL y otros caracteres de control     | se guardan sin ellos (Postgres no admite NUL) |
| N5   | A en curso, B se calla, A falla, llega C           | B queda «callada» y C avisa                    |
| N6   | falla apuntar si el aviso salió o no               | la denuncia sigue en pie: sin 500              |
| R3b  | el denunciado está desactivado                     | ReportedPlayerNotFoundError                   |
| R3c  | la cuenta de quien denuncia ya no está             | ReporterNotFoundError (401)                   |
| R3d  | el denunciado bloqueó a quien denuncia             | ReportedPlayerNotFoundError (no delata)       |
| R8   | el aviso                                           | motivo en español; correo marcado             |

R4 (motivo inválido, detalles de más de 500) lo cubre el DTO: ver el final.
"""

from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from src.modules.social.application.dto.player_report_dto import (
    ReportPlayerBodyDTO,
    ReportPlayerRequestDTO,
)
from src.modules.social.application.exceptions import (
    ReportedPlayerNotFoundError,
    ReporterNotFoundError,
    ReportLimitReachedError,
)
from src.modules.social.application.use_cases.report_player_use_case import ReportPlayerUseCase
from src.modules.social.domain.entities.friendship import Friendship
from src.modules.social.domain.entities.player_report import (
    MAX_REPORTS_PER_DAY,
    CannotReportYourselfError,
    PlayerReport,
    ReportedAccountGoneError,
    ReporterAccountGoneError,
)
from src.modules.social.domain.value_objects.friendship_id import FriendshipId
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
    # Fallido, y apuntado: no se confunde con uno que aún está saliendo
    assert guardada.notice_failed_at == e.ahora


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


def test_denunciar_con_500_caracteres_de_detalles_es_valido():
    """
    Given: unos detalles de exactamente 500 caracteres
    When: se valida el cuerpo
    Then: pasa (el tope son 500)
    """
    assert ReportPlayerBodyDTO(reason="OTHER", details="x" * 500).details == "x" * 500


async def test_denunciar_bloquea_a_quien_denuncia_antes_de_contar():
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


# --- Revisión del 1 dic 2026 ------------------------------------------------------------


async def test_denunciar_otra_vez_tras_un_aviso_que_no_salio_si_avisa():
    """
    Given: Una denuncia de Ana a Luis cuyo aviso no salió (buzón caído)
    When: Ana vuelve a denunciar a Luis antes de 24 horas, con el buzón ya bien
    Then: Esta sí avisa y queda avisada: solo cuenta como repetida la que se avisó
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    e.buzon.acepta = False
    await e.denuncia(ana, luis)
    e.buzon.acepta = True
    e.ahora += timedelta(hours=1)

    await e.denuncia(ana, luis, "HARASSMENT")

    assert [r.notified for r in e.guardadas()] == [False, True]
    assert len(e.buzon.enviados) == 2


async def test_denunciar_a_una_cuenta_desactivada_da_no_encontrado():
    """
    Given: Luis, con la cuenta desactivada
    When: Ana le denuncia
    Then: ReportedPlayerNotFoundError, como una cuenta que no existe; nada guardado
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    luis.deactivate()

    with pytest.raises(ReportedPlayerNotFoundError):
        await e.denuncia(ana, luis)

    assert e.guardadas() == [] and e.buzon.enviados == []


async def test_denunciar_sin_la_cuenta_de_quien_denuncia_no_culpa_al_denunciado():
    """
    Given: La cuenta de quien denuncia ya no existe (se borró a mitad de la petición)
    When: Denuncia a Luis
    Then: ReporterNotFoundError (la ruta da 401), no «el denunciado no existe»
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    async with e.usuarios:
        await e.usuarios.users.delete_by_id(ana.id)

    with pytest.raises(ReporterNotFoundError):
        await e.denuncia(ana, luis)

    assert e.guardadas() == []


async def test_denunciar_a_quien_te_bloqueo_da_no_encontrado():
    """
    Given: Luis ha bloqueado a Ana
    When: Ana le denuncia
    Then: ReportedPlayerNotFoundError, como el front (no delata el bloqueo); nada guardado
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    async with e.social:
        await e.social.friendships.add(
            Friendship.create_blocked(
                id=FriendshipId.generate(), blocker_id=luis.id, blocked_id=ana.id
            )
        )

    with pytest.raises(ReportedPlayerNotFoundError):
        await e.denuncia(ana, luis)

    assert e.guardadas() == [] and e.buzon.enviados == []


async def test_denunciar_a_quien_bloqueaste_tu_si_se_puede():
    """
    Given: Ana ha bloqueado a Luis (no al revés)
    When: Ana le denuncia
    Then: Se guarda y avisa: el bloqueo es suyo y lo sabe
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    async with e.social:
        await e.social.friendships.add(
            Friendship.create_blocked(
                id=FriendshipId.generate(), blocker_id=ana.id, blocked_id=luis.id
            )
        )

    await e.denuncia(ana, luis)

    assert len(e.guardadas()) == 1 and len(e.buzon.enviados) == 1


@pytest.mark.parametrize(
    ("motivo", "texto"),
    [
        ("INAPPROPRIATE_PHOTO", "Foto inapropiada"),
        ("OFFENSIVE_NAME", "Nombre o alias ofensivo"),
        ("IMPERSONATION", "Se hace pasar por otra persona"),
        ("HARASSMENT", "Acoso o insultos"),
        ("OTHER", "Otro motivo"),
    ],
)
async def test_denunciar_dice_el_motivo_en_espanol_y_marca_el_correo(motivo, texto):
    """
    Given: Una denuncia con cada motivo
    When: Sale el aviso
    Then: El motivo va en español en el asunto y en el cuerpo, y el correo de quien
          denuncia va marcado como el de su cuenta, quizá sin verificar
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")

    await e.denuncia(ana, luis, motivo)

    [aviso] = e.buzon.enviados
    assert texto in aviso["subject"] and texto in aviso["text"]
    assert "ana@example.com (correo de su cuenta, puede estar sin verificar)" in aviso["text"]


async def test_denunciar_dos_veces_seguidas_al_mismo_solo_avisa_una():
    """
    Given: Una denuncia de Ana a Luis guardada hace un minuto y aún sin marcar como avisada
           (su aviso está saliendo: dos peticiones a la vez)
    When: Llega otra de Ana a Luis
    Then: Se guarda sin otro aviso: la de hace un momento cuenta como en curso
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    async with e.social:
        await e.social.player_reports.add(
            PlayerReport.create(
                reporter_id=ana.id,
                reported_id=luis.id,
                reason="OTHER",
                created_at=e.ahora - timedelta(minutes=1),
            )
        )

    await e.denuncia(ana, luis)

    assert len(e.guardadas()) == 2
    assert e.buzon.enviados == []


@pytest.mark.parametrize(
    ("se_fue", "error"),
    [
        (ReportedAccountGoneError, ReportedPlayerNotFoundError),
        (ReporterAccountGoneError, ReporterNotFoundError),
    ],
)
async def test_denunciar_si_una_cuenta_se_borra_antes_de_guardar_no_da_500(se_fue, error):
    """
    Given: El denunciado (o quien denuncia) se borra entre la lectura y el guardado: la
           clave ajena de player_reports choca
    When: Se denuncia
    Then: El denunciado ausente da ReportedPlayerNotFoundError (404); quien denuncia
          ausente, ReporterNotFoundError (401); nada se avisa
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    e.social.player_reports.add_now = AsyncMock(side_effect=se_fue("gone"))

    with pytest.raises(error):
        await e.denuncia(ana, luis)

    assert e.buzon.enviados == []


async def test_denunciar_otra_vez_enseguida_tras_un_aviso_fallido_avisa():
    """
    Given: Una denuncia de Ana a Luis de hace 2 minutos cuyo aviso FALLÓ (apuntado)
    When: Ana vuelve a denunciarle, aún dentro de los 5 minutos
    Then: Esta sí avisa: una fallida nunca cuenta como «saliendo»
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    e.buzon.acepta = False
    await e.denuncia(ana, luis)
    e.buzon.acepta = True
    e.ahora += timedelta(minutes=2)

    await e.denuncia(ana, luis, "HARASSMENT")

    assert [r.notified for r in e.guardadas()] == [False, True]
    assert len(e.buzon.enviados) == 2


async def test_denunciar_con_nul_y_caracteres_de_control_los_quita_antes_de_guardar():
    """
    Given: Unos detalles con un NUL, un ESC, saltos de línea y texto normal
    When: Se denuncia
    Then: Se guardan sin NUL ni ESC (Postgres no admite NUL en un texto), con los saltos
          y el texto intactos; sin detalles, siguen sin detalles
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    pepe = await e.cuenta("Pepe")

    await e.denuncia(ana, luis, "OTHER", "hola\x00 mundo\x1b\nsegunda línea")
    await e.denuncia(ana, pepe, "OTHER", None)

    primera, segunda = e.guardadas()
    assert primera.details == "hola mundo\nsegunda línea"
    assert segunda.details is None


async def test_denunciar_tras_una_callada_y_una_fallida_avisa():
    """
    Given: A (Ana a Luis) aún con su aviso saliendo; B, enseguida, se calla por A; después
           el aviso de A falla
    When: Llega C, dentro de los 5 minutos de B
    Then: B queda marcada como callada (no es «saliendo») y C avisa: ni la fallida ni la
          callada callan a la siguiente
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    a = PlayerReport.create(
        reporter_id=ana.id, reported_id=luis.id, reason="OTHER", created_at=e.ahora
    )
    async with e.social:
        await e.social.player_reports.add(a)
    e.ahora += timedelta(minutes=1)
    await e.denuncia(ana, luis)  # B
    b = next(r for r in e.guardadas() if r.id != a.id)
    assert b.notice_skipped is True and e.buzon.enviados == []
    async with e.social:
        await e.social.player_reports.mark_notice_failed(a.id, e.ahora)
    e.ahora += timedelta(minutes=1)

    await e.denuncia(ana, luis)  # C

    assert len(e.buzon.enviados) == 1
    c = next(r for r in e.guardadas() if r.id not in (a.id, b.id))
    assert c.notified is True and c.notice_skipped is False


@pytest.mark.parametrize("metodo", ["mark_notified", "mark_notice_failed"])
async def test_denunciar_si_falla_apuntar_el_aviso_la_denuncia_sigue_en_pie(metodo, caplog):
    """
    Given: Una denuncia guardada cuyo aviso sale (o falla), y apuntarlo después falla
    When: Se denuncia
    Then: La respuesta es la de siempre (201), con un aviso en el log sin datos personales
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis")
    e.buzon.acepta = metodo == "mark_notified"
    setattr(e.social.player_reports, metodo, AsyncMock(side_effect=RuntimeError("bd caída")))

    respuesta = await e.denuncia(ana, luis)

    assert respuesta.message
    assert len(e.guardadas()) == 1
    textos = [r.getMessage() for r in caplog.records if r.levelno >= 30]
    assert any("RuntimeError" in t for t in textos)
    assert all("ana@example.com" not in t and "Luis" not in t for t in textos)
