"""
Reset Password Use Case

Caso de uso para completar el reseteo de contraseña (después de hacer clic en el enlace del email).
Este endpoint es público y NO requiere autenticación.

Security Features:
- Token de un solo uso (se invalida después del primer uso exitoso)
- Validación estricta de expiración (1 hora)
- Password policy enforcement (OWASP ASVS V2.1: 12+ chars, complejidad completa)
- Invalidación automática de TODAS las sesiones activas (refresh tokens revocados)
- Security logging completo

Post-Conditions:
- Token invalidado (password_reset_token = None)
- Password cambiado (hasheado con bcrypt 12 rounds)
- Todas las sesiones activas cerradas (refresh tokens revocados)
- Email de confirmación enviado al usuario
"""

import logging
from collections.abc import Sequence

from src.modules.user.application.dto.user_dto import (
    ResetPasswordRequestDTO,
    ResetPasswordResponseDTO,
)
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.rechazos_del_enlace_port import (
    RECHAZOS_POR_ENLACE,
    IRechazosDelEnlace,
)
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.services.cierra_lo_que_no_se_probo import (
    LoCerrado,
    avisa_de_la_toma,
    cierra_lo_que_no_se_probo,
    manda_sin_romper,
)
from src.modules.user.application.services.historial_de_contrasenas import (
    guarda_el_cambio,
    hashes_que_no_se_repiten,
    rechaza_si_ya_la_uso,
)
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.domain.entities.password_history import (
    CONTRASENAS_QUE_NO_SE_REPITEN,
    PasswordHistory,
)
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.exceptions.invalid_reset_token_error import InvalidResetTokenError
from src.modules.user.domain.exceptions.reset_link_locked_error import ResetLinkLockedError
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.password import (
    CodigoDeContrasena,
    InvalidPasswordError,
    Password,
)
from src.shared.application.concurrencia.bcrypt_executor import run_bcrypt

logger = logging.getLogger(__name__)


class ResetPasswordUseCase:
    """
    Caso de uso para completar el reseteo de contraseña.

    Responsabilidades:
    - Buscar usuario por token de reseteo
    - Validar token (coincidencia + expiración)
    - Cambiar contraseña (aplicando política de seguridad)
    - Invalidar token (uso único)
    - Revocar TODAS las sesiones activas del usuario
    - Enviar email de confirmación

    Security (OWASP A01, A02, A07):
    - Usuario no autenticado (endpoint público)
    - Token de un solo uso (se invalida después del primer uso)
    - Validación estricta de expiración (1 hora)
    - Password policy: 12+ chars, complejidad completa, no en blacklist
    - Logout forzado en todos los dispositivos
    """

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        email_service: IEmailService,
        *,
        security_audit: ISecurityAuditLogger,
        rechazos: IRechazosDelEnlace,
        revocaciones: IntentaLasRevocaciones | None = None,
    ):
        """
        Inicializa el caso de uso.

        Args:
            uow: Unit of Work para acceso a repositorios (users + refresh_tokens)
            email_service: Servicio para envío de emails (Mailgun)
            rechazos: Los rechazos por «ya usada» de cada enlace (ADR-057).
                Obligatorio: un control de seguridad no puede venir apagado
            revocaciones: Revoca, como último paso y en su propia sesión, los tokens de
                Apple de los vínculos que quita (ADR-060)
        """
        self._revocaciones = revocaciones
        self._security_audit = security_audit
        self._uow = uow
        self._email_service = email_service
        self._rechazos = rechazos

    async def _revoca_al_final(self, encoladas: Sequence[RevocacionPendiente]) -> None:
        """Los tokens de Apple encolados, ya confirmado todo y en su propia sesión."""
        if self._revocaciones is not None:
            await self._revocaciones.intenta(encoladas)

    async def _comprueba_y_calcula(
        self, user: User, historial: list[PasswordHistory], clave: str, nueva: str
    ) -> tuple[str | None, Password]:
        """
        La política (barata), las ya usadas (la actual incluida) y el hash de la nueva
        al final, como en el cambio de seguridad. Devuelve la actual comprobada, para
        ver con la fila bloqueada si cambió entretanto, y la nueva ya calculada.

        Un rechazo por «ya usada» no gasta el enlace, salvo el tercero (ADR-057). Cada
        intento reserva su plaza ANTES de los bcrypt: si no, varias peticiones a la vez
        pasaban todas antes de que se contara ninguna (/code-review). Al tercero el enlace
        se gasta y se responde RESET_LINK_LOCKED, para que la pantalla diga por qué; sin
        plaza también se gasta, con RESET_TOKEN_INVALID.
        """
        Password.comprueba_la_politica(nueva)
        if not self._rechazos.reserva(clave):
            # Sin plaza puede ser solo por intentos aún en curso (un doble toque): sin
            # saber si alguno fue «ya usada», el de siempre; el bloqueo lo dice solo el
            # intento que hace de verdad el tercer rechazo (/code-review)
            await self._gasta_el_enlace(user, clave)
            raise InvalidResetTokenError()
        rechazada = False
        try:
            actual = user.password.hashed_value if user.password else None
            await rechaza_si_ya_la_uso(nueva, hashes_que_no_se_repiten(actual, historial))
            calculada = await run_bcrypt(Password.from_plain_text, nueva)
        except InvalidPasswordError as e:
            if e.error_code != CodigoDeContrasena.REUSED:
                raise
            rechazada = True
            if self._rechazos.rechaza(clave) >= RECHAZOS_POR_ENLACE:
                await self._gasta_el_enlace(user, clave)
                raise ResetLinkLockedError() from e
            raise
        finally:
            if not rechazada:
                self._rechazos.libera(clave)
        return actual, calculada

    async def _rechaza_si_cambio_entretanto(
        self,
        bloqueada: User,
        saliente: str | None,
        comprobada: str | None,
        clave: str,
        origen: tuple[str, str],
    ) -> None:
        """
        Con la fila bloqueada: si la contraseña cambió desde que se comparó la nueva (un
        cambio de seguridad a la vez), la nueva no se comparó con la de ahora. El enlace
        es de antes de ese cambio: se gasta y hay que pedir otro (como B2-3 en el cambio
        de seguridad; revisión de la PR del ADR-057).
        """
        # Un enlace que ya no vale (un doble envío) sigue por reset_password, que lo
        # rechaza con su motivo de siempre (/code-review)
        if saliente == comprobada or not bloqueada.tiene_vigente_el_enlace(clave):
            return
        bloqueada.gasta_el_enlace_de_recuperacion(clave)
        await self._uow.users.save(bloqueada)
        await self._uow.commit()
        ip_address, user_agent = origen
        registra_sin_romper(
            "Reset password",
            lambda: self._security_audit.log_password_reset_completed(
                user_id=str(bloqueada.id.value),
                email=str(bloqueada.email.value),
                success=False,
                failure_reason="Password changed during reset",
                ip_address=ip_address,
                user_agent=user_agent,
            ),
        )
        raise InvalidResetTokenError()

    async def _gasta_el_enlace(self, user: User, clave: str) -> None:
        """El enlace, sin valor (si sigue siendo el vigente), con la fila bloqueada. Si la
        base falla, la respuesta y la línea del log de auditoría no cambian: el tope
        sigue cerrado en memoria (/code-review)."""
        try:
            async with self._uow:
                bloqueada = await self._uow.users.find_by_id_for_update(user.id)
                if bloqueada is not None and bloqueada.gasta_el_enlace_de_recuperacion(clave):
                    await self._uow.users.save(bloqueada)
        except Exception:
            logger.warning("Could not spend the reset link of user %s", user.id, exc_info=True)

    def _apunta_la_toma(
        self,
        user: User,
        cerrado: LoCerrado,
        ip_address: str,
        user_agent: str,
    ) -> None:
        """La toma, al log de seguridad, ya guardada: si el log falla, vale igual."""
        registra_sin_romper(
            "Account claim",
            lambda: self._security_audit.log_unverified_account_claimed(
                user_id=str(user.id.value),
                devices_revoked=cerrado.dispositivos,
                tokens_revoked=cerrado.tokens,
                links_removed=cerrado.vinculos_quitados,
                via="password_reset",
                ip_address=ip_address,
                user_agent=user_agent,
            ),
        )

    def _apunta_lo_cerrado(
        self,
        user: User,
        cerrado: LoCerrado | None,
        quitados: tuple[OAuthProvider, ...],
        ip_address: str,
        user_agent: str,
    ) -> None:
        """
        Al log, ya guardado: la toma (sin verificar), o cada proveedor (Google...) que se
        le quitó a una cuenta verificada, que no es una toma y no salía en ninguna línea: sin esto no
        quedaba rastro (Agustín, 8 nov 2026).
        """
        if cerrado is not None:
            self._apunta_la_toma(user, cerrado, ip_address, user_agent)
            return
        for proveedor in quitados:
            self._apunta_el_desvinculo(user, proveedor, ip_address, user_agent)

    def _apunta_el_desvinculo(
        self, user: User, proveedor: OAuthProvider, ip_address: str, user_agent: str
    ) -> None:
        """Un proveedor quitado al restablecer, al log con la red, ya guardado."""
        registra_sin_romper(
            f"{proveedor.value.capitalize()} unlink on reset",
            lambda: self._security_audit.log_oauth_account_unlinked(
                provider=proveedor,
                user_id=str(user.id.value),
                ip_address=ip_address,
                user_agent=user_agent,
                via="password_reset",
            ),
        )

    async def _avisa(
        self, user: User, cerrado: LoCerrado | None, quitados: tuple[OAuthProvider, ...]
    ) -> None:
        """
        El correo, ya guardado. Si se la quedó, el de cuenta asegurada, que ya dice cuál
        es la contraseña (BE #753); si no, el de contraseña cambiada, que dice además qué
        proveedores (Google, Apple) se le quitaron: sin eso, el dueño descubría que ya no
        entra con ellos al intentarlo (Agustín, 8 nov 2026). Si el correo falla, el restablecimiento ya está
        hecho: ni cambia la respuesta ni se pierde su línea en el log.
        """
        if cerrado is not None:
            await avisa_de_la_toma(self._email_service, user, "reset")
            return
        await manda_sin_romper(
            "Password changed notice",
            self._email_service.send_password_changed_notification(
                to_email=str(user.email.value),
                user_name=user.get_full_name(),
                providers_unlinked=tuple(p.value.capitalize() for p in quitados),
            ),
        )

    async def execute(self, request: ResetPasswordRequestDTO) -> ResetPasswordResponseDTO:
        """
        Ejecuta el caso de uso de reseteo de contraseña.

        Args:
            request: DTO con token, nueva contraseña y contexto de seguridad

        Returns:
            ResetPasswordResponseDTO con mensaje de confirmación

        Raises:
            ValueError: Si el token es inválido, expirado, o la contraseña no cumple la política

        Security Flow:
            1. Busca la cuenta por el SHA-256 del token (igualdad exacta: es la
               comprobación del token)
            2. Comprueba que el enlace no ha caducado (can_reset_password)
            3. Cambia contraseña (Password VO aplica política)
            4. Invalida token (uso único)
            5. Revoca TODOS los refresh tokens del usuario
            6. Envía email de confirmación

        Example:
            >>> request = ResetPasswordRequestDTO(
            ...     token="abc123...",
            ...     new_password="NewSecure123!",
            ...     ip_address="192.168.1.1"
            ... )
            >>> response = await use_case.execute(request)
            >>> print(response.message)
            "Contraseña reseteada exitosamente. Todas tus sesiones activas han sido cerradas..."
        """
        # Obtener security logger
        security_logger = self._security_audit

        # Valores por defecto para security logging
        ip_address = request.ip_address or "unknown"
        user_agent = request.user_agent or "unknown"

        # Buscar usuario por token de reseteo, en su propia transacción: cerrada antes
        # del bcrypt (BE #283)
        async with self._uow:
            user = await self._uow.users.find_by_password_reset_token(request.token)
            # Las recientes, en la misma lectura: la nueva no puede ser una de ellas
            # (antes la recuperación no lo miraba; ADR-057)
            # Solo con el enlace en plazo: uno caducado responde sin consultar nada más
            historial = (
                await self._uow.password_history.find_recent_by_user(
                    user.id, limit=CONTRASENAS_QUE_NO_SE_REPITEN
                )
                # Encontrado por su enlace: basta con que siga en plazo
                if user is not None
                and user.tiene_vigente_el_enlace(user.password_reset_token or "")
                else []
            )

        if not user:
            # Security Logging: Token inválido (usuario no encontrado)
            registra_sin_romper(
                "Reset password",
                lambda: security_logger.log_password_reset_completed(
                    user_id=None,
                    email="unknown",
                    success=False,
                    failure_reason="Invalid or expired token",
                    ip_address=ip_address,
                    user_agent=user_agent,
                ),
            )
            raise InvalidResetTokenError()
        # El usuario leído, con su tipo: `user` se reasigna más abajo y las lambdas
        # de los registros no ven el estrechamiento (mismo objeto)
        encontrado = user
        # El hash del enlace, el que guarda la cuenta (la encontró por él): con él se
        # cuentan los rechazos y se gasta, sin volver a calcular nada del token
        clave_del_enlace = user.password_reset_token or ""

        # Lo barato antes del bcrypt y sin transacción (BE #283): el token ya lo comprobó
        # la búsqueda; aquí, que el enlace no haya caducado (sin calcular nada). Luego
        # la política y el hash de la nueva
        try:
            if not user.can_reset_password(clave_del_enlace):
                raise InvalidResetTokenError()
            # La clave del enlace es el hash que ya guarda la cuenta (el código nuevo no
            # calcula hashes del token: CodeQL lo confundía con la contraseña nueva)
            actual, nueva = await self._comprueba_y_calcula(
                user, historial, clave_del_enlace, request.new_password
            )
        except ValueError as e:
            fallo = str(e)
            registra_sin_romper(
                "Reset password",
                lambda: security_logger.log_password_reset_completed(
                    user_id=str(encontrado.id.value),
                    email=str(encontrado.email.value),
                    success=False,
                    failure_reason=fallo,
                    ip_address=ip_address,
                    user_agent=user_agent,
                ),
            )
            raise

        # Todo con la fila bloqueada (revisión de #749): una toma por Google a la vez
        # borra el token, y entonces el enlace ya no vale; sin el bloqueo, el
        # restablecimiento seguía con la lectura de antes y deshacía la toma
        async with self._uow:
            bloqueada = await self._uow.users.find_by_id_for_update(user.id)
            # El token se vuelve a validar sobre la fila bloqueada, en reset_password
            if bloqueada is None:
                registra_sin_romper(
                    "Reset password",
                    lambda: security_logger.log_password_reset_completed(
                        user_id=str(encontrado.id.value),
                        email=str(encontrado.email.value),
                        success=False,
                        failure_reason="Account deleted during reset",
                        ip_address=ip_address,
                        user_agent=user_agent,
                    ),
                )
                raise InvalidResetTokenError()
            user = bloqueada
            # La que se va, de la fila bloqueada: al historial si no estaba (la del alta)
            saliente = user.password.hashed_value if user.password else None
            await self._rechaza_si_cambio_entretanto(
                user, saliente, actual, clave_del_enlace, (ip_address, user_agent)
            )

            # Sin verificar: quien usa el enlace de su buzón demuestra que el correo
            # es suyo, y se queda la cuenta (#749, pre-captura)
            sin_verificar = not user.email_verified

            # Sobre la fila bloqueada: que siga siendo el mismo enlace (otro pudo
            # gastarlo o pedir otro entretanto) y en plazo
            try:
                # reset_password() llama a can_reset_password() con el hash con el que
                # se encontró la cuenta; si ya no es el guardado o ha caducado, lanza
                # ValueError. La contraseña ya va calculada, sin bcrypt aquí
                user.reset_password(
                    hash_del_enlace_pedido=clave_del_enlace,
                    new_password=nueva,
                )
            except ValueError as e:
                # Security Logging: Reseteo fallido (token inválido, expirado o password inválido)
                fallo = str(e)
                registra_sin_romper(
                    "Reset password",
                    lambda: security_logger.log_password_reset_completed(
                        user_id=str(user.id.value),
                        email=str(user.email.value),
                        success=False,
                        failure_reason=fallo,
                        ip_address=ip_address,
                        user_agent=user_agent,
                    ),
                )
                raise  # Re-lanzar la excepción para que el API layer la maneje

            # Guardar el nuevo hash en el historial de contraseñas, revocar las
            # sesiones y guardar el usuario, en la MISMA transacción
            await guarda_el_cambio(self._uow, user.id, saliente, nueva.hashed_value)

            quitados: tuple[OAuthProvider, ...] = ()
            if sin_verificar:
                # Lo que dejó quien la creó o le cambió el correo, fuera: dispositivos,
                # sesiones y sus vínculos con proveedores (Google...)
                user.confirm_email_ownership()
                todo = await cierra_lo_que_no_se_probo(self._uow, user.id)
            else:
                # Sesiones, dispositivos Y sus vínculos (Google...): un acceso robado no sigue valiendo
                # hasta que caduque (OWASP A07; tabla de caminos de #749), ni un Google
                # que vinculó quien entró en la cuenta (BE #753, Agustín). Quien lo tenga
                # de verdad lo vuelve a vincular. No es una toma: ni su log ni su aviso
                todo = await cierra_lo_que_no_se_probo(self._uow, user.id)
                quitados = todo.proveedores_quitados
            cerrado = todo if sin_verificar else None

            # Y un cambio de correo pendiente, fuera: quizá lo pidió quien entró en
            # la cuenta (revisión de #749)
            user.cancel_email_change()

            # Guardar usuario con nueva contraseña y token invalidado
            await self._uow.users.save(user)
            # Commit automático al salir del contexto (todas las operaciones atomicas)

        self._apunta_lo_cerrado(user, cerrado, quitados, ip_address, user_agent)

        await self._avisa(user, cerrado, quitados)

        # Security Logging: Reseteo exitoso
        registra_sin_romper(
            "Reset password",
            lambda: security_logger.log_password_reset_completed(
                user_id=str(user.id.value),
                email=str(user.email.value),
                success=True,
                failure_reason=None,
                ip_address=ip_address,
                user_agent=user_agent,
            ),
        )

        # Lo último: los tokens de Apple de los vínculos quitados, en su propia sesión y
        # sin cambiar la respuesta (ADR-060)
        await self._revoca_al_final(todo.revocaciones)

        # Retornar mensaje de confirmación
        return ResetPasswordResponseDTO(
            message="Contraseña reseteada exitosamente. Todas tus sesiones activas han sido cerradas por seguridad.",
            email=str(user.email.value),
        )
