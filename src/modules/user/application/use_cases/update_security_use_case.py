"""
Update Security Use Case - Application Layer

Caso de uso para actualizar datos de seguridad del usuario: la contraseña, y/o pedir
un correo nuevo, que queda pendiente hasta confirmarlo desde su dirección (ADR-045).
Requiere validación de contraseña actual para autorizar los cambios.
Security Logging (v1.8.0): Registra cambios de contraseña y email.
"""

import logging
from dataclasses import dataclass

from src.modules.user.application.dto.user_dto import (
    SesionNuevaDTO,
    UpdateSecurityRequestDTO,
    UpdateSecurityResponseDTO,
    UserResponseDTO,
)
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.ports.token_service_interface import ITokenService
from src.modules.user.application.services.avisa_del_cambio_de_correo import (
    avisa_del_cambio_de_correo,
)
from src.modules.user.application.services.datos_del_acceso import datos_del_acceso
from src.modules.user.application.services.historial_de_contrasenas import (
    guarda_el_cambio,
    hashes_que_no_se_repiten,
    rechaza_si_ya_la_uso,
    ya_usada,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.domain.entities.password_history import CONTRASENAS_QUE_NO_SE_REPITEN
from src.modules.user.domain.entities.refresh_token import RefreshToken
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import (
    DuplicateEmailError,
    InvalidCredentialsError,
    UserNotFoundError,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.email import Email
from src.modules.user.domain.value_objects.password import (
    CodigoDeContrasena,
    InvalidPasswordError,
    Password,
)
from src.modules.user.domain.value_objects.user_device_id import UserDeviceId
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.application.concurrencia.bcrypt_executor import run_bcrypt
from src.shared.domain.services.instante_utc import ahora_en_utc, ahora_utc_sin_zona

logger = logging.getLogger(__name__)


class _CambiadaEntretantoError(InvalidCredentialsError):
    """La contraseña cambió entre la comprobación y el bloqueo: para el cliente, lo mismo
    que una contraseña mal tecleada; para el log de auditoría, otro motivo."""


def _rechaza_si_lo_usa_otro(encontrado: User | None, user_id: str, email: str | None) -> None:
    """La regla del correo ocupado, en un solo sitio: lo tiene otra cuenta."""
    if encontrado is not None and str(encontrado.id.value) != user_id:
        raise DuplicateEmailError(f"Email {email} is already in use")


def _motivo_del_fallo(error: Exception) -> str:
    """El motivo para el log de auditoría (L1-L3)."""
    if isinstance(error, _CambiadaEntretantoError):
        return "changed_during_request"
    if isinstance(error, InvalidCredentialsError):
        return "wrong_current_password"
    if isinstance(error, DuplicateEmailError):
        return "email_in_use"
    if getattr(error, "error_code", None) == CodigoDeContrasena.REUSED:
        return "password_reused"
    return "weak_password"


@dataclass(frozen=True)
class _Preparado:
    """Lo comprobado fuera de la transacción, para la fase con la fila bloqueada."""

    user_id_vo: UserId
    contrasena_leida: str | None
    nueva: Password | None


class UpdateSecurityUseCase:
    """
    Caso de uso: Actualizar datos de seguridad del usuario.

    Permite a un usuario autenticado actualizar su email y/o password,
    requiriendo verificación de la contraseña actual.
    """

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        email_service: IEmailService | None = None,
        *,
        security_audit: ISecurityAuditLogger,
        token_service: ITokenService | None = None,
    ):
        """
        Inicializa el caso de uso con sus dependencias.

        Args:
            uow: Unit of Work para manejar transacciones
            email_service: Servicio para envío de emails de verificación
        """
        self._security_audit = security_audit
        self._uow = uow
        self._email_service = email_service
        # Para la sesión nueva de quien cambia la contraseña (B-05)
        self._token_service = token_service

    async def _prepara(self, user_id: str, request: UpdateSecurityRequestDTO) -> _Preparado:
        """
        Fases 1 y 2 (BE #283): leer sin bloquear en una transacción que se cierra, y
        después, ya sin ninguna, todos los bcrypt: la contraseña actual, la política de
        la nueva (sin calcular nada), el historial y el hash de la nueva al final. Los
        errores: la actual, el correo ocupado y la nueva; de la nueva, la política antes
        que el historial (B2-6: una débil no gasta ningún bcrypt del historial).
        """
        user_id_vo = UserId(user_id)
        async with self._uow:
            user = await self._uow.users.find_by_id(user_id_vo)
            if not user:
                raise UserNotFoundError(f"User with id {user_id} not found")
            # La que se va a comprobar, guardada AHORA: si se leyera tras los bcrypt,
            # un cambio entretanto pasaría por la comprobada (test entre fases)
            leida = user.password.hashed_value if user.password else None
            historial = (
                await self._uow.password_history.find_recent_by_user(
                    user_id_vo, limit=CONTRASENAS_QUE_NO_SE_REPITEN
                )
                if request.new_password
                else []
            )
            ocupado = (
                await self._uow.users.find_by_email(Email(request.new_email))
                if request.new_email
                else None
            )

        if not await run_bcrypt(user.verify_password, request.current_password):
            raise InvalidCredentialsError("Current password is incorrect")
        # Aquí, para el orden de los errores (tras la contraseña); otra vez con la fila
        # bloqueada, en _handle_email_change: alguien pudo cogerlo entretanto
        _rechaza_si_lo_usa_otro(ocupado, user_id, request.new_email)

        nueva = None
        if request.new_password:
            # El orden de antes: la política (barata, sin calcular), el historial, y el
            # hash de la nueva al final, para no gastarlo con una repetida
            Password.comprueba_la_politica(request.new_password)
            # La actual también (la del alta no está en el historial, ADR-057). Ya se
            # verificó que es `current_password`: se compara en claro, sin otro bcrypt.
            # Solo si cabe entera en bcrypt (72 bytes): una antigua más larga (B-14)
            # vale por sus 72 primeros, y en claro no se vería igual (/code-review)
            if request.new_password == request.current_password:
                raise ya_usada()
            en_claro = len(request.current_password.encode()) <= Password.MAX_BYTES
            await rechaza_si_ya_la_uso(
                request.new_password,
                hashes_que_no_se_repiten(
                    None if en_claro else leida,
                    [h for h in historial if not (en_claro and h.password_hash == leida)],
                ),
            )
            nueva = await run_bcrypt(Password.from_plain_text, request.new_password)
        return _Preparado(user_id_vo=user_id_vo, contrasena_leida=leida, nueva=nueva)

    async def _bloquea_y_comprueba(self, preparado: _Preparado) -> User:
        """Fase 3: la fila bloqueada, y la contraseña tiene que seguir siendo la que se
        comprobó. Si cambió entretanto (un restablecimiento a la vez), la que tecleó ya
        no es la actual: el mismo error que si la hubiera tecleado mal (BE #283)."""
        user = await self._uow.users.find_by_id_for_update(preparado.user_id_vo)
        if not user:
            raise UserNotFoundError(f"User with id {preparado.user_id_vo.value} not found")
        actual = user.password.hashed_value if user.password else None
        if actual != preparado.contrasena_leida:
            raise _CambiadaEntretantoError("Current password is incorrect")
        return user

    async def _handle_email_change(
        self, user: User, new_email: str, user_id: str
    ) -> tuple[bool, str | None]:
        """El correo nuevo queda pendiente hasta confirmarlo desde su dirección (#749)."""
        email_vo = Email(new_email)
        _rechaza_si_lo_usa_otro(await self._uow.users.find_by_email(email_vo), user_id, new_email)

        # El mismo correo que ya tiene: nada que cambiar (como antes)
        if email_vo == user.email:
            return False, None
        token = user.request_email_change(new_email, ahora=ahora_utc_sin_zona())
        return True, token

    async def _handle_password_change(
        self, user: User, nueva: Password, user_id_vo: UserId
    ) -> tuple[bool, int]:
        """La nueva (ya calculada y comprobada contra el historial, fuera de la
        transacción), al historial, y se revocan los refresh tokens."""
        saliente = user.password.hashed_value if user.password else None
        user.change_password(nueva)

        # Al historial la que se va (si no estaba: la del alta) y la nueva, y la purga
        await guarda_el_cambio(self._uow, user_id_vo, saliente, nueva.hashed_value)

        # Revocar todos los refresh tokens, en bloque, con la cuenta ya bloqueada: cada
        # refresco toma antes un bloqueo compartido de la cuenta, así que el cambio
        # espera a los que estén en curso y los que lleguen después lo esperan a él;
        # ningún sucesor queda vivo ni hay interbloqueo (F-02). El cierre de sesión no
        # toca la fila de la cuenta: choca solo en los tokens, sin ciclo
        # Primero los dispositivos, bloqueados y en orden de id, y después sus tokens: el
        # mismo orden que los refrescos y el cierre de sesión, o se interbloquean
        # (/code-review de B-05). La hora, ya con todos bloqueados: un cierre de sesión
        # a la vez no se pisa
        dispositivos = await self._uow.user_devices.find_active_by_user_for_update(user_id_vo)
        tokens_revoked_count = await self._uow.refresh_tokens.revoke_all_for_user(user_id_vo)
        # Y todos los tokens de avisos (ADR-063, caso 8): la app de cada dispositivo
        # lo vuelve a mandar al abrirse con la sesión nueva
        await self._uow.push_tokens.delete_all_for_user(user_id_vo)

        # Y los accesos, al momento, en todos sus dispositivos: uno robado deja de valer
        # ya, no a los 15 minutos (auditoría de la fase 6, B-05). Los dispositivos siguen
        # activos y de fiar
        ahora = ahora_en_utc()
        for dispositivo in dispositivos:
            dispositivo.cierra_las_sesiones(ahora)
            await self._uow.user_devices.save(dispositivo)

        return True, tokens_revoked_count

    async def _sesion_nueva(
        self, user: User, dispositivo_actual: str | None
    ) -> SesionNuevaDTO | None:
        """
        El que cambió la contraseña sigue dentro: una sesión nueva para su dispositivo,
        emitida tras cerrar las de antes (decidido por Agustín el 14 nov 2026, B-05).
        Sin su dispositivo, o si ya no es suyo y activo, no hay sesión: le tocará entrar.
        """
        if self._token_service is None or not dispositivo_actual:
            return None
        try:
            device_id = UserDeviceId.from_string(dispositivo_actual)
        except (ValueError, TypeError):
            return None
        dispositivo = await self._uow.user_devices.find_by_id_and_user(
            device_id=device_id, user_id=user.id
        )
        if dispositivo is None:
            return None
        user_id = str(user.id.value)
        access_token = self._token_service.create_access_token(
            data=datos_del_acceso(user_id, dispositivo_actual)
        )
        refresh_token = self._token_service.create_refresh_token(data={"sub": user_id})
        await self._uow.refresh_tokens.save(
            RefreshToken.create(
                user_id=user.id, token=refresh_token, device_id=device_id, expires_in_days=7
            )
        )
        return SesionNuevaDTO(
            access_token=access_token,
            refresh_token=refresh_token,
            csrf_token=self._token_service.create_csrf_token(user_id),
        )

    def _log_security_changes(
        self,
        password_changed: bool,
        email_changed: bool,
        tokens_revoked_count: int,
        user_id: str,
        ip_address: str,
        user_agent: str,
    ) -> None:
        """Registra los cambios de seguridad en el audit trail."""
        if password_changed:
            registra_sin_romper(
                "Update security",
                lambda: self._security_audit.log_password_changed(
                    user_id=user_id,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    old_password_verified=True,
                ),
            )

            if tokens_revoked_count > 0:
                registra_sin_romper(
                    "Update security",
                    lambda: self._security_audit.log_refresh_token_revoked(
                        user_id=user_id,
                        ip_address=ip_address,
                        user_agent=user_agent,
                        tokens_revoked_count=tokens_revoked_count,
                        reason="password_change",
                    ),
                )

        if email_changed:
            registra_sin_romper(
                "Update security",
                lambda: self._security_audit.log_email_changed(
                    user_id=user_id,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    email_verification_required=True,
                ),
            )

    async def _avisa_del_cambio_de_correo(self, user: User, new_email: str, token: str) -> None:
        """El enlace al correo nuevo y el aviso al de antes. Un fallo no tumba el cambio."""
        if not self._email_service:
            return
        await avisa_del_cambio_de_correo(self._email_service, user, new_email, token)

    async def execute(
        self, user_id: str, request: UpdateSecurityRequestDTO
    ) -> UpdateSecurityResponseDTO:
        """
        Ejecuta el caso de uso de actualización de seguridad.

        Args:
            user_id: ID del usuario autenticado (del JWT token)
            request: DTO con los datos a actualizar, password actual y contexto de seguridad

        Returns:
            UpdateSecurityResponseDTO con el usuario actualizado

        Security Logging (v1.8.0):
            - Registra cambio de contraseña (severity HIGH)
            - Registra cambio de email (severity HIGH)
            - Revoca refresh tokens si cambia contraseña

        Raises:
            UserNotFoundError: Si el usuario no existe
            InvalidCredentialsError: Si la contraseña actual es incorrecta
            DuplicateEmailError: Si el nuevo email ya está en uso
            ValueError: Si los datos no son válidos
        """
        # Valores por defecto para security logging
        ip_address = request.ip_address or "unknown"
        user_agent = request.user_agent or "unknown"

        try:
            preparado = await self._prepara(user_id, request)

            async with self._uow:
                user = await self._bloquea_y_comprueba(preparado)
                user_id_vo = preparado.user_id_vo

                # Tracking de cambios
                email_changed = False
                password_changed = False
                tokens_revoked_count = 0
                token_del_cambio = None

                # Procesar cambio de email
                if request.new_email:
                    email_changed, token_del_cambio = await self._handle_email_change(
                        user, request.new_email, user_id
                    )

                # Procesar cambio de password
                sesion_nueva = None
                if preparado.nueva is not None:
                    password_changed, tokens_revoked_count = await self._handle_password_change(
                        user, preparado.nueva, user_id_vo
                    )
                    sesion_nueva = await self._sesion_nueva(user, request.dispositivo_actual)
                    # Un correo pendiente que no se pide ahora, fuera: quizá lo pidió quien
                    # entró con la contraseña de antes (/code-review de la rama)
                    if not email_changed:
                        user.cancel_email_change()

                # Guardar cambios
                await self._uow.users.save(user)
                # El context manager (__aexit__) hace commit automático y publica eventos
        except (InvalidCredentialsError, DuplicateEmailError, InvalidPasswordError) as error:
            # Al log de auditoría con su motivo (L1-L3); el cliente recibe lo de siempre
            motivo = _motivo_del_fallo(error)
            registra_sin_romper(
                "Update security",
                lambda: self._security_audit.log_security_change_failed(
                    user_id=user_id,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    reason=motivo,
                ),
            )
            raise

        # Security Logging
        self._log_security_changes(
            password_changed,
            email_changed,
            tokens_revoked_count,
            user_id,
            ip_address,
            user_agent,
        )

        # El enlace, al correo nuevo; el aviso, al de antes
        # Con el correo cambiado, `new_email` siempre llega: el `is not None` es para el tipo
        if email_changed and token_del_cambio and request.new_email is not None:
            await self._avisa_del_cambio_de_correo(user, request.new_email, token_del_cambio)

        # Construir respuesta
        return UpdateSecurityResponseDTO(
            user=UserResponseDTO.model_validate(user),
            message=(
                "Email change pending confirmation"
                if email_changed
                else "Security settings updated successfully"
            ),
            sesion_nueva=sesion_nueva,
        )
