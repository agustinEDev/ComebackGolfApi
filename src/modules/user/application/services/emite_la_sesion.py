"""
La sesión de quien entra con un proveedor de identidad (Google, y los que vengan).

Ya resuelta la cuenta: una desactivada no entra; si no, dispositivo, tokens, la sesión
guardada con la fila bloqueada (y el vínculo todavía en su sitio), el aviso de inicio
en un dispositivo nuevo y el log del acceso. Lo mismo para cualquier proveedor.
"""

from dataclasses import dataclass
from typing import Protocol

from src.modules.user.application.dto.device_dto import (
    UNRESOLVED_IP_PLACEHOLDER,
    AvisoDeNuevoInicioRequestDTO,
    RegisterDeviceRequestDTO,
    RegisterDeviceResponseDTO,
    agente_para_el_registro,
)
from src.modules.user.application.ports.aviso_de_nuevo_inicio_port import IAvisoDeNuevoInicio
from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.ports.token_service_interface import ITokenService
from src.modules.user.application.services.datos_del_acceso import datos_del_acceso
from src.modules.user.application.services.guarda_la_sesion import (
    CUENTA_DESACTIVADA,
    activa,
    guarda_la_sesion,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.domain.entities.refresh_token import RefreshToken
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.exceptions import AccountDeactivatedException
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_device_id import UserDeviceId


class RegistraElDispositivo(Protocol):
    """El registro del dispositivo (`RegisterDeviceUseCase`), sin importar el caso de uso:
    los servicios no dependen de los casos de uso (sin ciclos entre subpaquetes)."""

    async def execute(self, request: RegisterDeviceRequestDTO) -> RegisterDeviceResponseDTO:
        """Registra o actualiza el dispositivo."""
        ...


@dataclass(frozen=True)
class DatosDeLaPeticion:
    """Lo de la petición HTTP que hace falta para el dispositivo y el log (de la ruta)."""

    ip_address: str | None
    user_agent: str | None
    device_id_from_cookie: str | None
    installed_app: bool
    country_code: str | None


@dataclass(frozen=True)
class SesionEmitida:
    """Los tokens de la sesión nueva y su dispositivo."""

    access_token: str
    refresh_token: str
    csrf_token: str
    device_id: str


class EmiteLaSesion:
    """Emite la sesión de una cuenta ya resuelta por su identidad externa."""

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        token_service: ITokenService,
        register_device_use_case: RegistraElDispositivo,
        aviso_de_nuevo_inicio: IAvisoDeNuevoInicio,
        *,
        security_audit: ISecurityAuditLogger,
    ):
        self._uow = uow
        self._token_service = token_service
        self._register_device_use_case = register_device_use_case
        # El correo de «nuevo inicio de sesión» (BE #737)
        self._aviso_de_nuevo_inicio = aviso_de_nuevo_inicio
        self._security_audit = security_audit

    def _apunta_el_acceso(
        self,
        user: User,
        identidad: IdentidadExterna,
        peticion: DatosDeLaPeticion,
        motivo: str | None,
    ) -> None:
        """El intento de acceso al log de seguridad (con motivo, rechazado)."""
        registra_sin_romper(
            f"{identidad.nombre_del_proveedor} login",
            lambda: self._security_audit.log_login_attempt(
                user_id=str(user.id.value),
                # Sin el del proveedor (no siempre lo manda), el de la cuenta
                email=identidad.email or str(user.email.value),
                success=motivo is None,
                failure_reason=motivo,
                ip_address=peticion.ip_address or "unknown",
                user_agent=peticion.user_agent or "unknown",
            ),
        )

    async def _register_device(
        self, peticion: DatosDeLaPeticion, user_id_str: str
    ) -> tuple[UserDeviceId, str, bool, bool]:
        """Register device: (device_id, device_id_str, avisa, lo dio de alta este login)."""
        # Siempre con dispositivo, también sin User-Agent (auditoría OWASP, A07)
        device_request = RegisterDeviceRequestDTO(
            user_id=user_id_str,
            user_agent=agente_para_el_registro(peticion.user_agent),
            ip_address=peticion.ip_address or UNRESOLVED_IP_PLACEHOLDER,
            device_id_from_cookie=peticion.device_id_from_cookie,
            installed_app=peticion.installed_app,
            country_code=peticion.country_code,
        )
        device_response = await self._register_device_use_case.execute(device_request)
        return (
            UserDeviceId.from_string(device_response.device_id),
            device_response.device_id,
            # Sin su cookie (nuevo, o solo por la huella) avisa (BE #737)
            device_response.is_new_device or not device_response.recognized_by_cookie,
            device_response.is_new_device,
        )

    async def emite(
        self,
        user: User,
        identidad: IdentidadExterna,
        peticion: DatosDeLaPeticion,
        *,
        es_alta: bool,
    ) -> SesionEmitida:
        """
        La sesión de la cuenta, o el rechazo.

        Raises:
            AccountDeactivatedException: La cuenta está desactivada
            ValueError: La cuenta o su vínculo cambiaron a la vez
        """
        # Una cuenta desactivada no entra (BE #744, auditoría OWASP): ni sesión, ni
        # dispositivo, ni correo de «nuevo inicio», como con la contraseña
        if not user.is_active:
            self._apunta_el_acceso(user, identidad, peticion, "Account deactivated by admin")
            raise AccountDeactivatedException()

        # Sin mirar el bloqueo por fallos de contraseña (BE #732): el proveedor ya
        # demuestra que es él, y una cuenta solo con él no tiene contraseña buena con la
        # que defenderse. Tampoco pone el respaldo a cero: suma todas las redes y se
        # acaba con su hora
        device_id, device_id_str, es_nuevo, dado_de_alta = await self._register_device(
            peticion, str(user.id.value)
        )

        # Después del dispositivo: el token de acceso lleva su id (BE #737)
        access_token = self._token_service.create_access_token(
            data=datos_del_acceso(str(user.id.value), device_id_str)
        )
        refresh_token_jwt = self._token_service.create_refresh_token(
            data={"sub": str(user.id.value)}
        )
        refresh_token_entity = RefreshToken.create(
            user_id=user.id, token=refresh_token_jwt, device_id=device_id, expires_in_days=7
        )

        # Con la fila bloqueada y la cuenta como al resolverla: activa y con ESTE vínculo
        # (a la vez, una toma pudo quitárselo; #749, tabla de caminos)
        async def comprueba(actual: User | None) -> str | None:
            """Activa y con ESTA identidad vinculada a esta cuenta; si no, el motivo."""
            motivo = await activa(actual)
            if motivo is not None:
                return motivo
            vinculo = await self._uow.oauth_accounts.find_by_provider_and_provider_user_id(
                identidad.provider, identidad.subject
            )
            if vinculo is None or vinculo.user_id != user.id:
                return f"{identidad.nombre_del_proveedor} unlinked during sign-in"
            return None

        async def guarda() -> None:
            # Con la fila bloqueada: entró con su proveedor, así que el cupo diario de
            # correos de restablecer vuelve a cero (fase 3, M-2)
            user.reinicia_el_cupo_de_reset()
            await self._uow.users.save(user)
            await self._uow.refresh_tokens.save(refresh_token_entity)

        motivo = await guarda_la_sesion(
            self._uow, user.id, comprueba, guarda, device_id if dado_de_alta else None
        )
        if motivo is not None:
            self._apunta_el_acceso(user, identidad, peticion, motivo)
            if motivo == CUENTA_DESACTIVADA:
                raise AccountDeactivatedException()
            raise ValueError(motivo)

        # Si entra desde un dispositivo nuevo, se le avisa por correo (BE #737); el alta
        # no avisa: es crear la cuenta. Al correo de la CUENTA, no al del proveedor: si
        # la cuenta se vinculó con otra dirección, o lo comprometido es la cuenta del
        # proveedor, el aviso tiene que llegar a su dueño (auditoría OWASP, 5 nov 2026)
        await self._aviso_de_nuevo_inicio.avisa(
            AvisoDeNuevoInicioRequestDTO(
                user_id=str(user.id.value),
                email=user.email.value if user.email else (identidad.email or ""),
                nombre=user.first_name,
                device_id=device_id_str,
                desconocido=es_nuevo,
                verificado=user.is_email_verified(),
                es_alta=es_alta,
            )
        )

        self._apunta_el_acceso(user, identidad, peticion, None)

        return SesionEmitida(
            access_token=access_token,
            refresh_token=refresh_token_jwt,
            csrf_token=self._token_service.create_csrf_token(str(user.id.value)),
            device_id=device_id_str,
        )
