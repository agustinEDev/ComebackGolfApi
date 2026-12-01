"""
Borrar la propia cuenta (1 dic 2026): DeleteOwnAccountUseCase.

| Caso | Situación                                         | Resultado                                     |
|------|---------------------------------------------------|-----------------------------------------------|
| D1   | contraseña buena, sin actividad de otros          | borrada; correo, aviso al buzón y auditoría   |
| D2   | contraseña buena, con actividad de otros          | desactivada y sin sesiones; correo y aviso    |
| D3   | contraseña equivocada                             | InvalidCredentialsError; nada cambia          |
| D4   | sin contraseña, código bueno                      | borrada (o desactivada si tiene actividad)    |
| D5   | código equivocado / caducado / gastado / 5 fallos | InvalidDeletionCodeError; al 5.º se anula     |
| D6   | es administrador                                  | AdminCannotDeleteOwnAccountError; nada cambia |
| D7   | confirmación que no toca                          | ConfirmationMethodMismatchError               |
| E1   | fallan los correos                                | el borrado vale igual; aviso sin datos        |
"""

import logging
from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from src.modules.user.application.dto.account_deletion_dto import (
    DeleteOwnAccountRequestDTO,
)
from src.modules.user.application.use_cases import delete_own_account_use_case as modulo
from src.modules.user.application.use_cases.delete_own_account_use_case import (
    DeleteOwnAccountUseCase,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import (
    InvalidCredentialsError,
    UserStillReferencedError,
)
from src.modules.user.domain.exceptions import (
    AdminCannotDeleteOwnAccountError,
    ConfirmationMethodMismatchError,
    InvalidDeletionCodeError,
)
from src.modules.user.domain.value_objects.codigo_de_borrado import hash_del_codigo
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.asyncio

CLAVE = "SecureP@ssw0rd123"
CODIGO = "042137"
MOTIVOS = ["has created 1 competition(s)", "has recorded hole scores in one or more matches"]


class _Buzon:
    def __init__(self, acepta: bool = True):
        self.acepta = acepta
        self.enviados: list[dict] = []

    async def send(self, subject: str, text: str, reply_to: str | None) -> bool:
        self.enviados.append({"subject": subject, "text": text, "reply_to": reply_to})
        return self.acepta


class _Escenario:
    """La cuenta, sus piezas y el caso de uso, con un reloj que se puede adelantar."""

    def __init__(self, motivos: list[str] | None = None):
        self.uow = InMemoryUnitOfWork()
        self.actividad = Mock()
        self.actividad.motivos_en_la_transaccion_abierta = AsyncMock(
            return_value=list(motivos or [])
        )
        self.correo = Mock()
        self.correo.send_account_deleted_notice = AsyncMock(return_value=True)
        self.correo.send_account_deactivated_notice = AsyncMock(return_value=True)
        self.buzon = _Buzon()
        self.auditoria = Mock()
        self.limpieza = Mock()
        self.limpieza.execute = AsyncMock(return_value=0)
        self.ahora = ahora_utc_sin_zona()
        self.caso = DeleteOwnAccountUseCase(
            self.uow,
            self.actividad,
            email_service=self.correo,
            buzon=self.buzon,
            security_audit=self.auditoria,
            quick_match_purge=self.limpieza,
            reloj=lambda: self.ahora,
        )

    async def con_contrasena(self, admin: bool = False) -> User:
        user = User.create(
            first_name="Carlos", last_name="Ruiz", email_str="carlos@test.com", plain_password=CLAVE
        )
        user.set_is_admin(admin)
        async with self.uow:
            await self.uow.users.save(user)
        return user

    async def sin_contrasena(self, codigo: str | None = CODIGO, admin: bool = False) -> User:
        user = User.create_from_oauth(
            first_name="Ana", last_name="Google", email_str="ana.g@example.com"
        )
        user.set_is_admin(admin)
        if codigo is not None:
            user.guarda_el_codigo_de_borrado(hash_del_codigo(codigo), self.ahora)
        async with self.uow:
            await self.uow.users.save(user)
        return user

    async def lee(self, user: User) -> User | None:
        async with self.uow:
            return await self.uow.users.find_by_id(user.id)

    async def borra(self, user: User, password: str | None = None, code: str | None = None):
        return await self.caso.execute(
            DeleteOwnAccountRequestDTO(
                user_id=str(user.id.value),
                password=password,
                code=code,
                ip_address="203.0.113.9",
                user_agent="UA",
            )
        )


# --- D1 ---------------------------------------------------------------------------------


async def test_borrar_sin_actividad_con_su_contrasena_la_borra_del_todo():
    """
    Given: Una cuenta con contraseña y sin actividad de la que dependan otros
    When: Su dueño pide borrarla con su contraseña
    Then: deleted: la cuenta ya no existe, sus partidas rápidas tiradas se purgan, le
          llega el correo de cuenta borrada, el buzón de la app recibe el aviso con su id
          y queda en el log de seguridad
    """
    e = _Escenario()
    user = await e.con_contrasena()

    respuesta = await e.borra(user, password=CLAVE)

    assert respuesta.result == "deleted"
    assert await e.lee(user) is None
    e.limpieza.execute.assert_awaited_once_with(str(user.id))
    e.correo.send_account_deleted_notice.assert_awaited_once_with("carlos@test.com", "Carlos")
    e.correo.send_account_deactivated_notice.assert_not_awaited()
    [aviso] = e.buzon.enviados
    assert str(user.id) in aviso["text"] and "deleted" in aviso["subject"].lower()
    e.auditoria.log_account_deleted_by_owner.assert_called_once()
    datos = e.auditoria.log_account_deleted_by_owner.call_args.kwargs
    assert (datos["user_id"], datos["outcome"]) == (str(user.id), "deleted")


# --- D2 ---------------------------------------------------------------------------------


async def test_borrar_con_actividad_de_otros_la_desactiva_y_cierra_sus_sesiones(monkeypatch):
    """
    Given: Una cuenta con actividad de la que dependen otros (torneos, golpes)
    When: Su dueño pide borrarla con su contraseña
    Then: deactivated: sigue existiendo, inactiva, con sus sesiones revocadas en la misma
          transacción; correo de cuenta desactivada y aviso al buzón con su id y los
          motivos, para terminar la supresión a mano; sin purga de partidas
    """
    e = _Escenario(motivos=MOTIVOS)
    user = await e.con_contrasena()
    revoca = AsyncMock(return_value=(2, 3))
    monkeypatch.setattr(modulo, "revoca_sus_sesiones", revoca)

    respuesta = await e.borra(user, password=CLAVE)

    assert respuesta.result == "deactivated"
    guardada = await e.lee(user)
    assert guardada is not None and guardada.is_active is False
    revoca.assert_awaited_once_with(e.uow, user.id)
    e.limpieza.execute.assert_not_awaited()
    e.correo.send_account_deactivated_notice.assert_awaited_once_with("carlos@test.com", "Carlos")
    e.correo.send_account_deleted_notice.assert_not_awaited()
    [aviso] = e.buzon.enviados
    assert str(user.id) in aviso["text"]
    for motivo in MOTIVOS:
        assert motivo in aviso["text"]
    datos = e.auditoria.log_account_deleted_by_owner.call_args.kwargs
    assert (datos["outcome"], datos["devices_revoked"], datos["tokens_revoked"]) == (
        "deactivated",
        2,
        3,
    )


# --- D3 ---------------------------------------------------------------------------------


async def test_borrar_con_la_contrasena_equivocada_no_cambia_nada():
    """
    Given: Una cuenta con contraseña
    When: Se pide borrarla con otra contraseña
    Then: InvalidCredentialsError (la ruta da 401 CURRENT_PASSWORD_INCORRECT); la cuenta
          sigue activa, sin correos ni avisos, y el fallo va al log de seguridad
    """
    e = _Escenario()
    user = await e.con_contrasena()

    with pytest.raises(InvalidCredentialsError):
        await e.borra(user, password="Otra!Clave-Distinta9")

    guardada = await e.lee(user)
    assert guardada is not None and guardada.is_active is True
    assert e.buzon.enviados == []
    e.correo.send_account_deleted_notice.assert_not_awaited()
    e.auditoria.log_account_deleted_by_owner.assert_not_called()
    datos = e.auditoria.log_security_change_failed.call_args.kwargs
    assert datos["reason"] == "wrong_current_password"


# --- D4 ---------------------------------------------------------------------------------


async def test_borrar_sin_contrasena_con_el_codigo_bueno_la_borra():
    """
    Given: Una cuenta solo de Google con un código pedido
    When: Se pide borrarla con ese código
    Then: deleted
    """
    e = _Escenario()
    user = await e.sin_contrasena()

    respuesta = await e.borra(user, code=CODIGO)

    assert respuesta.result == "deleted"
    assert await e.lee(user) is None
    e.correo.send_account_deleted_notice.assert_awaited_once_with("ana.g@example.com", "Ana")


async def test_borrar_sin_contrasena_con_actividad_la_desactiva_y_gasta_el_codigo():
    """
    Given: Una cuenta solo de Google con actividad de otros y un código pedido
    When: Se pide borrarla con ese código
    Then: deactivated, y el código queda gastado
    """
    e = _Escenario(motivos=MOTIVOS)
    user = await e.sin_contrasena()

    respuesta = await e.borra(user, code=CODIGO)

    assert respuesta.result == "deactivated"
    guardada = await e.lee(user)
    assert guardada is not None and guardada.is_active is False
    assert guardada.deletion_code_hash is None


# --- D5 ---------------------------------------------------------------------------------


async def test_borrar_con_un_codigo_equivocado_cuenta_un_fallo_y_no_cambia_nada():
    """
    Given: Una cuenta solo de Google con un código pedido
    When: Se pide borrarla con otro código
    Then: InvalidDeletionCodeError, un fallo apuntado; la cuenta sigue activa y sin avisos
    """
    e = _Escenario()
    user = await e.sin_contrasena()

    with pytest.raises(InvalidDeletionCodeError):
        await e.borra(user, code="999999")

    guardada = await e.lee(user)
    assert guardada is not None and guardada.is_active is True
    assert guardada.deletion_code_attempts == 1
    assert e.buzon.enviados == []
    e.actividad.motivos_en_la_transaccion_abierta.assert_not_awaited()


async def test_borrar_con_un_codigo_caducado_no_vale():
    """
    Given: Un código pedido hace más de 15 minutos
    When: Se pide borrar con él
    Then: InvalidDeletionCodeError, y la cuenta sigue
    """
    e = _Escenario()
    user = await e.sin_contrasena()
    e.ahora += timedelta(minutes=15, seconds=1)

    with pytest.raises(InvalidDeletionCodeError):
        await e.borra(user, code=CODIGO)

    assert await e.lee(user) is not None


async def test_borrar_sin_haber_pedido_codigo_no_vale():
    """
    Given: Una cuenta solo de Google que no ha pedido código
    When: Se pide borrar con uno cualquiera
    Then: InvalidDeletionCodeError
    """
    e = _Escenario()
    user = await e.sin_contrasena(codigo=None)

    with pytest.raises(InvalidDeletionCodeError):
        await e.borra(user, code=CODIGO)


async def test_borrar_tras_cinco_fallos_anula_el_codigo_y_ni_el_bueno_vale():
    """
    Given: Un código pedido
    When: Se falla cinco veces y después se manda el bueno
    Then: El quinto fallo anula el código (sin hash guardado) y el bueno ya no vale
    """
    e = _Escenario()
    user = await e.sin_contrasena()

    for _ in range(5):
        with pytest.raises(InvalidDeletionCodeError):
            await e.borra(user, code="999999")

    guardada = await e.lee(user)
    assert guardada is not None and guardada.deletion_code_hash is None
    with pytest.raises(InvalidDeletionCodeError):
        await e.borra(user, code=CODIGO)
    assert await e.lee(user) is not None


async def test_borrar_con_un_codigo_ya_usado_no_vale_otra_vez():
    """
    Given: Un código ya usado (la cuenta quedó desactivada con él)
    When: Se vuelve a mandar
    Then: InvalidDeletionCodeError: un código no vale dos veces
    """
    e = _Escenario(motivos=MOTIVOS)
    user = await e.sin_contrasena()
    await e.borra(user, code=CODIGO)

    with pytest.raises(InvalidDeletionCodeError):
        await e.borra(user, code=CODIGO)


# --- D6 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("con_contrasena", [True, False])
async def test_borrar_siendo_administrador_se_rechaza_sin_cambiar_nada(con_contrasena):
    """
    Given: Una cuenta de administrador (con o sin contraseña)
    When: Pide borrarse con su confirmación buena
    Then: AdminCannotDeleteOwnAccountError; la cuenta sigue activa y sin avisos
    """
    e = _Escenario()
    if con_contrasena:
        user = await e.con_contrasena(admin=True)
        peticion = {"password": CLAVE}
    else:
        user = await e.sin_contrasena(admin=True)
        peticion = {"code": CODIGO}

    with pytest.raises(AdminCannotDeleteOwnAccountError):
        await e.borra(user, **peticion)

    guardada = await e.lee(user)
    assert guardada is not None and guardada.is_active is True
    assert e.buzon.enviados == []
    e.auditoria.log_account_deleted_by_owner.assert_not_called()


# --- D7 ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("con_contrasena", "peticion"),
    [
        (True, {"code": CODIGO}),
        (True, {}),
        (True, {"password": CLAVE, "code": CODIGO}),
        (False, {"password": CLAVE}),
        (False, {}),
        (False, {"password": CLAVE, "code": CODIGO}),
    ],
)
async def test_borrar_con_la_confirmacion_que_no_toca_se_rechaza(con_contrasena, peticion):
    """
    Given: Una cuenta con o sin contraseña
    When: Llega la confirmación del otro tipo, las dos o ninguna
    Then: ConfirmationMethodMismatchError; la cuenta sigue
    """
    e = _Escenario()
    user = await (e.con_contrasena() if con_contrasena else e.sin_contrasena())

    with pytest.raises(ConfirmationMethodMismatchError):
        await e.borra(user, **peticion)

    assert await e.lee(user) is not None


# --- E1 ---------------------------------------------------------------------------------


async def test_borrar_con_los_correos_caidos_la_borra_igual_y_lo_avisa_sin_datos(caplog):
    """
    Given: El correo al usuario lanza un error y el buzón no lo acepta
    When: Su dueño borra la cuenta
    Then: deleted igualmente; un aviso (WARNING) por el correo al usuario y un ERROR por
          el buzón, que lleva el id de la cuenta (para Sentry) y nunca su correo ni su nombre
    """
    e = _Escenario()
    e.correo.send_account_deleted_notice = AsyncMock(side_effect=RuntimeError("caído"))
    e.buzon.acepta = False
    user = await e.con_contrasena()

    with caplog.at_level(logging.WARNING):
        respuesta = await e.borra(user, password=CLAVE)

    assert respuesta.result == "deleted"
    assert await e.lee(user) is None
    avisos = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    errores = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(avisos) == 1 and len(errores) == 1
    assert str(user.id) in errores[0]
    for texto in avisos + errores:
        assert "carlos@test.com" not in texto and "Carlos" not in texto


# --- Revisión del 1 dic 2026 ------------------------------------------------------------


async def test_borrar_decide_con_la_actividad_leida_con_la_fila_bloqueada():
    """
    Given: Una cuenta con contraseña
    When: Su dueño la borra
    Then: Los motivos se leen DESPUÉS de bloquear su fila, en la misma transacción: una
          inscripción o un torneo creados mientras se comprobaba la contraseña cuentan
    """
    e = _Escenario()
    user = await e.con_contrasena()
    orden: list[str] = []
    bloquea = e.uow.users.find_by_id_for_update

    async def con_bloqueo(user_id):
        orden.append("bloqueo")
        return await bloquea(user_id)

    async def motivos(user_id):
        orden.append("motivos")
        return []

    e.uow.users.find_by_id_for_update = con_bloqueo
    e.actividad.motivos_en_la_transaccion_abierta = AsyncMock(side_effect=motivos)

    await e.borra(user, password=CLAVE)

    assert orden == ["bloqueo", "motivos"]


async def test_borrar_si_el_borrado_choca_con_una_clave_ajena_la_desactiva():
    """
    Given: Una cuenta sin motivos conocidos, pero que algo de la base de datos aún
           referencia (el borrado choca con una clave ajena)
    When: Su dueño la borra
    Then: No da un 500: queda deactivated, con la baja pedida apuntada, y el buzón recibe
          el motivo para terminar a mano
    """
    e = _Escenario()
    user = await e.con_contrasena()
    e.uow.users.delete_by_id_now = AsyncMock(side_effect=UserStillReferencedError("referenced"))

    respuesta = await e.borra(user, password=CLAVE)

    assert respuesta.result == "deactivated"
    guardada = await e.lee(user)
    assert guardada is not None and guardada.is_active is False
    assert guardada.deletion_requested_at == e.ahora
    [aviso] = e.buzon.enviados
    assert "could not be deleted" in aviso["text"]


async def test_borrar_con_actividad_apunta_la_baja_pedida_en_la_cuenta():
    """
    Given: Una cuenta con actividad de otros
    When: Su dueño la borra y queda desactivada
    Then: La cuenta guarda cuándo pidió la baja (deletion_requested_at), en la misma
          transacción: la supresión pendiente no depende de que llegue el correo
    """
    e = _Escenario(motivos=MOTIVOS)
    user = await e.con_contrasena()

    await e.borra(user, password=CLAVE)

    guardada = await e.lee(user)
    assert guardada.deletion_requested_at == e.ahora


async def test_borrar_del_todo_no_deja_el_correo_en_el_aviso_al_buzon():
    """
    Given: Una cuenta sin actividad de otros
    When: Su dueño la borra
    Then: El aviso al buzón va sin «Responder a» (no queda su correo); con la cuenta
          desactivada sí va, para poder escribirle durante la supresión
    """
    borrada, desactivada = _Escenario(), _Escenario(motivos=MOTIVOS)
    await borrada.borra(await borrada.con_contrasena(), password=CLAVE)
    await desactivada.borra(await desactivada.con_contrasena(), password=CLAVE)

    assert borrada.buzon.enviados[0]["reply_to"] is None
    assert desactivada.buzon.enviados[0]["reply_to"] == "carlos@test.com"


async def test_borrar_con_codigo_si_entretanto_puso_contrasena_se_rechaza_sin_gastarlo():
    """
    Given: Una cuenta solo de Google con un código válido que, entre la comprobación y el
           bloqueo de su fila, pasa a tener contraseña (un restablecimiento a la vez)
    When: Se pide borrarla con el código
    Then: ConfirmationMethodMismatchError con la fila bloqueada, ANTES de gastar el
          código; la cuenta sigue activa
    """
    e = _Escenario()
    user = await e.sin_contrasena()
    bloquea = e.uow.users.find_by_id_for_update

    async def con_contrasena_nueva(user_id):
        bloqueada = await bloquea(user_id)
        bloqueada.change_password("Otra!Clave-Nueva-2026")
        return bloqueada

    e.uow.users.find_by_id_for_update = con_contrasena_nueva

    with pytest.raises(ConfirmationMethodMismatchError):
        await e.borra(user, code=CODIGO)

    guardada = await e.lee(user)
    assert guardada is not None and guardada.is_active is True
    assert guardada.deletion_code_hash is not None
