import secrets
from datetime import datetime, timedelta
from typing import Literal

from src.modules.user.domain.exceptions.account_deletion_exceptions import (
    AccountAnonymizedError,
)
from src.modules.user.domain.exceptions.email_change_exceptions import (
    EmailChangeExpiredError,
    EmailChangeInvalidError,
)
from src.modules.user.domain.exceptions.invalid_reset_token_error import InvalidResetTokenError
from src.modules.user.domain.exceptions.verification_token_expired_error import (
    VerificationTokenExpiredError,
)
from src.shared.domain.services.instante_utc import ahora_en_utc, ahora_utc_sin_zona
from src.shared.domain.value_objects.country_code import CountryCode
from src.shared.domain.value_objects.gender import Gender

from ..errors.user_errors import InvalidAvatarPresetError
from ..value_objects import terms_of_service
from ..value_objects.avatar_source import AvatarSource
from ..value_objects.email import Email, InvalidEmailError
from ..value_objects.ficha_federativa import (
    AVISO_APAGADO,
    AVISO_PENDIENTE,
    PAIS_DE_LA_FEDERACION,
    normalizar_licencia,
)
from ..value_objects.handicap import Handicap
from ..value_objects.language import Language
from ..value_objects.password import Password
from ..value_objects.time_zone import TimeZone
from ..value_objects.token_hash import hash_del_enlace
from ..value_objects.user_avatar_upload_id import UserAvatarUploadId
from ..value_objects.user_id import UserId

# Account Lockout Configuration
# El RESPALDO de la cuenta (BE #732, ADR-043): suma los fallos de todas las redes,
# contra un ataque repartido. Cada red se frena antes por su cuenta (correo + red),
# y el dispositivo fiable del dueño no se bloquea con estos
MAX_FAILED_ATTEMPTS = 50
FAILED_ATTEMPTS_WINDOW = timedelta(hours=1)
LOCKOUT_DURATION_MINUTES = 30
# Al fallo 25 de la hora se avisa al dueño, sin bloquear
FAILED_ATTEMPTS_EARLY_NOTICE = 25
# Contra el ataque lento (49 por hora sin llegar nunca a 50): 150 en 24 horas
# bloquean 24 horas a los dispositivos desconocidos
MAX_FAILED_ATTEMPTS_PER_DAY = 150
FAILED_ATTEMPTS_DAY_WINDOW = timedelta(hours=24)
DAY_LOCKOUT = timedelta(hours=24)

# Los enlaces del correo (fase 3, F-04/F-05/F-10): se guardan con su SHA-256, nunca en
# claro, y caducan. La verificación vale 48 horas; restablecer la contraseña, una hora
VERIFICATION_TOKEN_LIFETIME = timedelta(hours=48)
PASSWORD_RESET_TOKEN_LIFETIME = timedelta(hours=1)
# Registrarse con el correo de una cuenta verificada avisa al dueño, como mucho uno al
# día por cuenta (fase 3, B2)
REGISTER_ATTEMPT_NOTICE_INTERVAL = timedelta(hours=24)
# «Olvidé mi contraseña»: como mucho 10 correos por cuenta en 24 horas, vengan de donde
# vengan (fase 3, H2). Cada red tiene antes su 3/hora por correo (H1)
MAX_PASSWORD_RESET_EMAILS_PER_DAY = 10
PASSWORD_RESET_EMAILS_WINDOW = timedelta(hours=24)
# El código por correo para borrar una cuenta sin contraseña (1 dic 2026): vale 15
# minutos y se anula al quinto fallo. Se guarda su bcrypt, nunca el código
DELETION_CODE_LIFETIME = timedelta(minutes=15)
MAX_DELETION_CODE_ATTEMPTS = 5
# El código para reautenticarse sin contraseña antes de vincular o desvincular un proveedor
# (ADR-061): el mismo mecanismo, en su PROPIA casilla, 10 minutos y 5 fallos
REAUTHENTICATION_CODE_LIFETIME = timedelta(minutes=10)
MAX_REAUTHENTICATION_CODE_ATTEMPTS = 5

# La cuenta borrada se anonimiza (2 dic 2026): el nombre con el que se pinta lo jugado con
# los demás y el correo que ocupa su sitio, propio de cada cuenta y que nunca recibe nada
# (`.example` es un dominio reservado, RFC 2606; `.invalid` no pasa la validación)
NOMBRE_ANONIMO = "Jugador"
APELLIDO_ANONIMO = "eliminado"
NOMBRE_VISIBLE_ANONIMO = f"{NOMBRE_ANONIMO} {APELLIDO_ANONIMO}"
DOMINIO_ANONIMO = "deleted.example"


def correo_anonimo(user_id: UserId) -> Email:
    """El correo que ocupa el sitio del suyo en una cuenta anonimizada: único por cuenta."""
    return Email(f"deleted-{user_id.value}@{DOMINIO_ANONIMO}")


def correo_de_usuario(texto: str) -> Email:
    """
    Un correo que pone una persona (al darse de alta, con Google o al cambiarlo): el de
    siempre, salvo que sea del dominio reservado a las cuentas borradas o de un subdominio
    suyo, sin mirar mayúsculas (2 dic 2026). La única regla de ese dominio.

    Raises:
        InvalidEmailError: si no es un correo válido, o es del dominio reservado
    """
    correo = Email(texto)
    dominio = correo.value.rsplit("@", 1)[1].lower()
    if dominio == DOMINIO_ANONIMO or dominio.endswith(f".{DOMINIO_ANONIMO}"):
        raise InvalidEmailError("El correo no es válido.")
    return correo


# Avatar Configuration
AVATAR_PRESET_COUNT = 10
AVATAR_MAX_STORED_UPLOADS = 5

# Cuanto puede ir por delante la ultima visita al feed antes de darla por mala:
# lo justo para el desfase entre relojes, no las horas de una zona horaria
FEED_SEEN_FUTURE_TOLERANCE = timedelta(minutes=5)


def _como_password(contrasena: str | Password) -> Password:
    """La contraseña como Value Object: ya calculada, tal cual (el bcrypt se hizo fuera
    de la transacción, BE #283); en texto plano, se valida y se calcula aquí."""
    if isinstance(contrasena, Password):
        if not contrasena.de_texto_plano:
            # Un hash cualquiera se saltaría la política (revisores del bloque 2)
            raise ValueError("A ready Password must come from Password.from_plain_text")
        return contrasena
    return Password.from_plain_text(contrasena)


class User:
    """
    Entidad User - Representa un usuario en el sistema.

    Un usuario es alguien que puede registrarse, hacer login
    y participar en torneos Ryder Cup.
    """

    def _validate_profile_update(
        self,
        first_name: str | None,
        last_name: str | None,
        country_code_str: str | None,
        gender_str: str | None = None,
        alias: str | None = None,
    ) -> None:
        """Valida los datos nuevos del perfil antes de aplicarlos."""
        if (
            first_name is None
            and last_name is None
            and country_code_str is None
            and gender_str is None
            and alias is None
        ):
            raise ValueError(
                "At least one field (first_name, last_name, country_code, gender or alias) "
                "must be provided"
            )
        if first_name is not None and first_name.strip() == "":
            raise ValueError("first_name cannot be empty")
        if last_name is not None and last_name.strip() == "":
            raise ValueError("last_name cannot be empty")

    def _detect_profile_changes(
        self,
        first_name: str | None,
        last_name: str | None,
        country_code_str: str | None,
        gender_str: str | None = None,
        alias: str | None = None,
    ) -> tuple[
        bool,
        bool,
        bool,
        bool,
        bool,
        CountryCode | None,
        Gender | None,
        str | None,
    ]:
        """Qué campos del perfil cambian respecto a los actuales."""
        old_first_name = self.first_name
        old_last_name = self.last_name
        old_country_code = self.country_code
        old_gender = self.gender
        first_name_changed = first_name is not None and first_name != old_first_name
        last_name_changed = last_name is not None and last_name != old_last_name
        new_country_code = old_country_code
        country_code_changed = False
        if country_code_str is not None:
            new_country_code = CountryCode(country_code_str) if country_code_str else None
            country_code_changed = new_country_code != old_country_code
        new_gender = old_gender
        gender_changed = False
        if gender_str is not None:
            new_gender = Gender(gender_str) if gender_str else None
            gender_changed = new_gender != old_gender
        # Mismo convenio que country_code y gender: `None` es "no lo han
        # mandado" y la cadena vacía es "quítamelo". Sin esa distinción no
        # habría forma de volver al nombre real una vez puesto un alias
        old_alias = self.alias
        new_alias = old_alias
        alias_changed = False
        if alias is not None:
            new_alias = alias or None
            alias_changed = new_alias != old_alias
        return (
            first_name_changed,
            last_name_changed,
            country_code_changed,
            gender_changed,
            alias_changed,
            new_country_code,
            new_gender,
            new_alias,
        )

    def __init__(
        self,
        id: UserId,
        email: Email,
        password: Password | None,
        first_name: str,
        last_name: str,
        alias: str | None = None,
        handicap: Handicap | None = None,
        handicap_updated_at: datetime | None = None,
        rfeg_licence: str | None = None,
        rfeg_notice: str | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        email_verified: bool = False,
        verification_token: str | None = None,
        verification_token_expires_at: datetime | None = None,
        country_code: CountryCode | None = None,
        password_reset_token: str | None = None,
        reset_token_expires_at: datetime | None = None,
        password_reset_emails_in_window: int = 0,
        password_reset_window_started_at: datetime | None = None,
        register_attempt_notice_at: datetime | None = None,
        pending_email: str | None = None,
        pending_email_token: str | None = None,
        pending_email_expires_at: datetime | None = None,
        failed_login_attempts: int = 0,
        locked_until: datetime | None = None,
        failed_login_window_started_at: datetime | None = None,
        failed_login_notice_at: datetime | None = None,
        failed_login_day_attempts: int = 0,
        failed_login_day_window_started_at: datetime | None = None,
        is_admin: bool = False,
        is_active: bool = True,
        feed_last_seen_at: datetime | None = None,
        share_activity: bool = True,
        gender: Gender | None = None,
        avatar_source: AvatarSource = AvatarSource.NONE,
        avatar_preset_id: int | None = None,
        active_avatar_upload_id: UserAvatarUploadId | None = None,
        terms_accepted_at: datetime | None = None,
        terms_version: str | None = None,
        deletion_code_hash: str | None = None,
        deletion_code_expires_at: datetime | None = None,
        deletion_code_attempts: int = 0,
        anonymized_at: datetime | None = None,
        reauth_code_hash: str | None = None,
        reauth_code_expires_at: datetime | None = None,
        reauth_code_attempts: int = 0,
        apple_deletion_requested_at: datetime | None = None,
        language: Language | None = None,
        time_zone: TimeZone | None = None,
    ):
        # Asignación de atributos privados (encapsulación)
        """La cuenta, con todos sus campos (también el correo pendiente, #749)."""
        self._id = id
        self._email = email
        self._password = password
        self._first_name = first_name
        self._last_name = last_name
        self._alias = alias
        self._handicap = handicap
        self._handicap_updated_at = handicap_updated_at
        # La ficha federativa que confirmó como suya y el aviso fijo «Confirma tu ficha
        # federativa» (pendiente, apagado por él o nada), ADR-070
        self._rfeg_licence, self._rfeg_notice = rfeg_licence, rfeg_notice
        self._created_at = created_at or ahora_utc_sin_zona()
        self._updated_at = updated_at or ahora_utc_sin_zona()
        self._email_verified = email_verified
        # Los dos enlaces, con su hash (fase 3, C3)
        self._verification_token = verification_token
        self._verification_token_expires_at = verification_token_expires_at
        self._country_code = country_code
        self._password_reset_token = password_reset_token
        self._reset_token_expires_at = reset_token_expires_at
        # El cupo diario de correos de restablecer (H2) y el último aviso de registro (B2)
        self._password_reset_emails_in_window = password_reset_emails_in_window
        self._password_reset_window_started_at = password_reset_window_started_at
        self._register_attempt_notice_at = register_attempt_notice_at
        # El correo nuevo, hasta que se confirme desde la dirección nueva (#749)
        self._pending_email = pending_email
        self._pending_email_token = pending_email_token
        self._pending_email_expires_at = pending_email_expires_at
        self._failed_login_attempts = failed_login_attempts
        self._locked_until = locked_until
        self._failed_login_window_started_at = failed_login_window_started_at
        self._failed_login_notice_at = failed_login_notice_at
        self._failed_login_day_attempts = failed_login_day_attempts
        self._failed_login_day_window_started_at = failed_login_day_window_started_at
        self._is_admin = is_admin
        self._is_active = is_active
        self._feed_last_seen_at = feed_last_seen_at
        self._share_activity = share_activity
        self._gender = gender
        self._avatar_source = avatar_source
        self._avatar_preset_id = avatar_preset_id
        self._active_avatar_upload_id = active_avatar_upload_id
        self._terms_accepted_at = terms_accepted_at
        self._terms_version = terms_version
        self._deletion_code_hash = deletion_code_hash
        self._deletion_code_expires_at = deletion_code_expires_at
        self._deletion_code_attempts = deletion_code_attempts
        self._anonymized_at = anonymized_at
        # El código para reautenticarse sin contraseña, en su casilla (ADR-061)
        self._reauth_code_hash = reauth_code_hash
        self._reauth_code_expires_at = reauth_code_expires_at
        self._reauth_code_attempts = reauth_code_attempts
        # Apple pidió borrarla (account-delete) y algo en juego la retiene (ADR-062)
        self._apple_deletion_requested_at = apple_deletion_requested_at
        # Sus preferencias (ADR-064): el idioma y la zona de los avisos al móvil. None en
        # las cuentas de antes: el idioma sale del país y la zona es la de Madrid
        self._language = language
        self._time_zone = time_zone

    # ===========================================
    # PROPERTIES (Encapsulación — solo lectura)
    # ===========================================

    @property
    def id(self) -> UserId:
        return self._id

    @property
    def email(self) -> Email:
        return self._email

    @property
    def password(self) -> Password | None:
        """La contraseña, o None si la cuenta no tiene (solo Google)."""
        return self._password

    @property
    def first_name(self) -> str:
        return self._first_name

    @property
    def last_name(self) -> str:
        return self._last_name

    @property
    def alias(self) -> str | None:
        """El apodo público, o None si esta persona no ha puesto ninguno."""
        return self._alias

    @property
    def handicap(self) -> Handicap | None:
        return self._handicap

    @property
    def handicap_updated_at(self) -> datetime | None:
        return self._handicap_updated_at

    @property
    def rfeg_licence(self) -> str | None:
        """La licencia de la ficha federativa que confirmó como suya, o None."""
        return self._rfeg_licence

    @property
    def rfeg_notice(self) -> str | None:
        """El estado del aviso de la ficha: `AVISO_PENDIENTE`, `AVISO_APAGADO` o None."""
        return self._rfeg_notice

    @property
    def es_de_la_federacion(self) -> bool:
        """Si a esta cuenta se la busca en la RFEG: solo las de España (ADR-070)."""
        return self._country_code is not None and self._country_code.value == PAIS_DE_LA_FEDERACION

    @property
    def rfeg_record_pending(self) -> bool:
        """
        Si hay que enseñarle el aviso fijo «Confirma tu ficha federativa»: la
        federación no le encontró y él no ha dicho que no está federado.
        """
        return self._rfeg_notice == AVISO_PENDIENTE

    @property
    def created_at(self) -> datetime:
        return self._created_at

    @property
    def updated_at(self) -> datetime:
        return self._updated_at

    @property
    def email_verified(self) -> bool:
        return self._email_verified

    @property
    def verification_token(self) -> str | None:
        """El SHA-256 del token del enlace de verificación, nunca el token."""
        return self._verification_token

    @property
    def verification_token_expires_at(self) -> datetime | None:
        """Cuándo caduca el enlace de verificación (48 h tras generarlo)."""
        return self._verification_token_expires_at

    @property
    def register_attempt_notice_at(self) -> datetime | None:
        """Cuándo se avisó al dueño del último intento de registro con su correo."""
        return self._register_attempt_notice_at

    @property
    def password_reset_emails_in_window(self) -> int:
        """Los correos de restablecer enviados en la ventana de 24 h en curso."""
        return self._password_reset_emails_in_window

    @property
    def password_reset_window_started_at(self) -> datetime | None:
        """Cuándo empezó la ventana de 24 h de los correos de restablecer."""
        return self._password_reset_window_started_at

    @property
    def country_code(self) -> CountryCode | None:
        return self._country_code

    @property
    def password_reset_token(self) -> str | None:
        """El SHA-256 del token del enlace de restablecer, nunca el token."""
        return self._password_reset_token

    @property
    def pending_email_token(self) -> str | None:
        """El token del enlace que confirma el correo nuevo, si hay cambio pendiente."""
        return self._pending_email_token

    @property
    def pending_email_expires_at(self) -> datetime | None:
        """Hasta cuándo vale el cambio pendiente."""
        return self._pending_email_expires_at

    def pending_email_at(self, ahora: datetime) -> str | None:
        """El correo pendiente, si lo hay y no ha caducado a esa hora."""
        pendiente = self._pending_email
        if pendiente is None or self.pending_email_expires_at is None:
            return None
        return pendiente if ahora <= self.pending_email_expires_at else None

    @property
    def pending_email(self) -> str | None:
        """El correo pendiente ahora (para la respuesta del perfil)."""
        return self.pending_email_at(ahora_utc_sin_zona())

    @property
    def reset_token_expires_at(self) -> datetime | None:
        return self._reset_token_expires_at

    @property
    def failed_login_attempts(self) -> int:
        return self._failed_login_attempts

    @property
    def locked_until(self) -> datetime | None:
        return self._locked_until

    @property
    def failed_login_window_started_at(self) -> datetime | None:
        """Cuándo empezó la hora en la que se cuentan los fallos del respaldo."""
        return self._failed_login_window_started_at

    @property
    def failed_login_notice_at(self) -> datetime | None:
        """El último correo de «intentos fallidos» (BE #732): uno por hora como mucho."""
        return self._failed_login_notice_at

    def apunta_el_aviso_de_fallos(self, ahora: datetime) -> None:
        """Reserva el correo de intentos fallidos: cuenta para el tope de uno por hora."""
        self._failed_login_notice_at = ahora
        self._updated_at = ahora

    def devuelve_el_aviso_de_fallos(self, anterior: datetime | None) -> None:
        """Un aviso reservado que no salió: vuelve el que había antes."""
        self._failed_login_notice_at = anterior

    @property
    def is_admin(self) -> bool:
        return self._is_admin

    @property
    def is_active(self) -> bool:
        return self._is_active

    @property
    def feed_last_seen_at(self) -> datetime | None:
        """Cuándo miró su feed por última vez. None si nunca lo ha abierto."""
        return self._feed_last_seen_at

    @property
    def share_activity(self) -> bool:
        """Si sus logros se publican en el feed de sus amigos."""
        return self._share_activity

    def mark_feed_as_seen(self, at: datetime) -> None:
        """
        Deja de avisar de lo publicado hasta esta fecha.

        Nunca hacia atras: una marca con un reloj que va por detras (otro
        servidor, un ajuste de hora) resucitaria como novedad lo ya visto.

        Salvo que la guardada vaya por delante mas de
        `FEED_SEEN_FUTURE_TOLERANCE`: eso ya no es desfase de reloj sino una
        marca vieja en hora local de un servidor que no esta en UTC, y
        respetarla congelaria el aviso esas horas.
        """
        previa = self._feed_last_seen_at
        if previa is None or at > previa or previa - at > FEED_SEEN_FUTURE_TOLERANCE:
            self._feed_last_seen_at = at

    def set_activity_sharing(self, enabled: bool) -> None:
        """
        Enciende o apaga la publicación de logros.

        Apagarlo no basta con dejar de generar eventos nuevos: lo ya publicado
        también debe retirarse, y de eso se encarga el caso de uso.
        """
        self._share_activity = enabled

    @property
    def gender(self) -> Gender | None:
        return self._gender

    @property
    def avatar_source(self) -> AvatarSource:
        return self._avatar_source

    @property
    def avatar_preset_id(self) -> int | None:
        return self._avatar_preset_id

    @property
    def active_avatar_upload_id(self) -> UserAvatarUploadId | None:
        return self._active_avatar_upload_id

    @property
    def terms_accepted_at(self) -> datetime | None:
        """
        Cuándo aceptó la versión de `terms_version` (UTC), o None si nunca.

        Es la primera aceptación de esa versión: aceptarla otra vez no la cambia.
        """
        return self._terms_accepted_at

    @property
    def terms_version(self) -> str | None:
        """La versión más reciente de los Términos que ha aceptado, o None si nunca."""
        return self._terms_version

    @property
    def terms_accepted(self) -> bool:
        """
        Si tiene aceptada la versión VIGENTE de los Términos.

        Haber aceptado una anterior no basta: al cambiar la versión vigente,
        todos vuelven a aceptar.
        """
        return self._terms_version == terms_of_service.current_terms_version()

    def accept_terms(self, version: str) -> bool:
        """
        Deja constancia de que acepta esa versión de los Términos, con la hora de ahora (UTC).

        Idempotente: si ya tenía aceptada esa misma versión no cambia nada, ni
        la fecha, para que la fecha guardada sea la de la primera aceptación.

        Args:
            version: La versión aceptada (la vigente, la decide quien llama)

        Returns:
            True si ha cambiado algo; False si ya la tenía aceptada

        Raises:
            ValueError: Si la versión está vacía o no cabe en la columna
        """
        terms_of_service.validate_terms_version(version)
        if self._terms_version == version:
            return False
        self._terms_version = version
        self._terms_accepted_at = ahora_en_utc()
        self._updated_at = ahora_utc_sin_zona()
        return True

    def set_preset_avatar(self, preset_id: int) -> None:
        """
        Activa un avatar predefinido (catálogo fijo 1..AVATAR_PRESET_COUNT).

        Preset y foto subida son mutuamente excluyentes: activar un preset
        desactiva cualquier foto subida como avatar activo (sin borrar el
        historial de subidas, que se conserva para poder volver a él).
        """
        if not (1 <= preset_id <= AVATAR_PRESET_COUNT):
            raise InvalidAvatarPresetError(
                f"preset_id debe estar entre 1 y {AVATAR_PRESET_COUNT}, recibido: {preset_id}"
            )
        self._avatar_source = AvatarSource.PRESET
        self._avatar_preset_id = preset_id
        self._active_avatar_upload_id = None
        self._updated_at = ahora_utc_sin_zona()

    def set_uploaded_avatar(self, upload_id: UserAvatarUploadId) -> None:
        """
        Activa como avatar una foto ya subida por el propio usuario (nueva o del historial).

        Mutuamente excluyente con el preset: activar una foto subida desactiva
        cualquier preset activo.
        """
        self._avatar_source = AvatarSource.UPLOAD
        self._avatar_preset_id = None
        self._active_avatar_upload_id = upload_id
        self._updated_at = ahora_utc_sin_zona()

    def clear_avatar(self) -> None:
        """Quita el avatar activo (vuelve al placeholder por defecto). No borra el historial de subidas."""
        self._avatar_source = AvatarSource.NONE
        self._avatar_preset_id = None
        self._active_avatar_upload_id = None
        self._updated_at = ahora_utc_sin_zona()

    def get_full_name(self) -> str:
        """
        Devuelve el nombre LEGAL del usuario.

        No mira el alias a propósito: la búsqueda de hándicap en la RFEG y los
        correos transaccionales van por aquí, y la federación busca por el
        nombre con el que uno está federado. Para enseñar a alguien por
        pantalla, `display_name`.
        """
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def display_name(self) -> str:
        """
        El nombre con el que la aplicación pinta a esta persona: su alias si
        lo tiene, y si no su nombre completo.

        Este es el ÚNICO sitio donde vive ese fallback. El backend lo resuelve
        y lo manda ya resuelto para que el frontend no reparta `alias || nombre`
        por cada pantalla.
        """
        return self._alias or self.get_full_name()

    def display_name_or_legal(self, use_real_name: bool) -> str:
        """
        `display_name`, salvo que quien pregunta quiera el nombre legal.

        Quién quiere una cosa u otra —y por qué— no es asunto de esta
        entidad: le llega ya decidido en el argumento. Este agregado no sabe
        en qué pantalla ni en qué contexto se está preguntando, y no tiene
        que saberlo.

        Es el único sitio donde vive esta segunda excepción al fallback de
        `display_name`, igual que ese es el único sitio del primero: sin él,
        cada pantalla que quisiera la excepción escribiría por su cuenta el
        mismo `get_full_name() if ... else display_name`, listas para quedar
        descoordinadas en cuanto una cambiara sin las otras.
        """
        return self.get_full_name() if use_real_name else self.display_name

    def has_valid_email(self) -> bool:
        """Verifica si el usuario tiene un email válido."""
        return self.email is not None

    def is_valid(self) -> bool:
        """Verifica si el usuario es válido (todos los campos requeridos)."""
        return (
            self.has_valid_email()
            and self.first_name.strip() != ""
            and self.last_name.strip() != ""
        )

    @property
    def has_password(self) -> bool:
        """Verifica si el usuario tiene password (False para OAuth-only users)."""
        return self.password is not None

    def verify_password(self, plain_password: str) -> bool:
        """Verifica si el password plano coincide con el hasheado."""
        if self.password is None:
            # Una cuenta solo de Google: el mismo bcrypt que las demás, o el
            # tiempo de respuesta delataría que el email está registrado (#281)
            return Password.verifica_contra_el_relleno(plain_password)
        return self.password.verify(plain_password)

    def update_handicap(self, new_handicap: float | None) -> None:
        """
        Actualiza el hándicap del usuario.

        Valida que el hándicap esté en el rango permitido (-10.0 a 54.0).

        Args:
            new_handicap: Nuevo valor del hándicap (None para eliminar)

        Raises:
            ValueError: Si el hándicap no está en el rango válido
        """
        # Validar si es un Handicap válido usando el Value Object
        if new_handicap is not None:
            validated = Handicap(new_handicap)  # Valida el rango
            self._handicap = validated
        else:
            self._handicap = None

        # Actualizar timestamps
        # handicap_updated_at se guarda en UTC (columna timezone-aware) para que el
        # frontend pueda convertirlo correctamente a la hora local del usuario.
        now = ahora_utc_sin_zona()
        self._handicap_updated_at = ahora_en_utc()
        self._updated_at = now

    def confirma_ficha_federativa(self, licencia: str) -> None:
        """
        Apunta la ficha federativa que el jugador ha dicho que es la suya.

        Desde entonces su hándicap se consulta por esa licencia y no por su
        nombre: la conserva aunque cambie el nombre (decidido el 23 dic 2026).
        Que la ficha sea compatible con su nombre lo comprueba quien llama, que
        es quien ha preguntado a la federación.

        Raises:
            LicenciaFederativaNoValidaError: Si no tiene forma de licencia
        """
        self._rfeg_licence = normalizar_licencia(licencia)
        self._rfeg_notice = None
        self._updated_at = ahora_utc_sin_zona()

    def desvincula_ficha_federativa(self) -> None:
        """
        «No soy yo»: olvida la ficha; el hándicap que tuviera se queda.

        Pero deja de constar como actualizado hoy: ese hándicap venía de una ficha que no
        era la suya, y el siguiente refresco (al entrar, o el de una competición) tiene
        que volver a preguntar por su nombre en vez de darlo por bueno hasta mañana.
        """
        if self.rfeg_licence is None:
            return
        self._rfeg_licence = None
        self._handicap_updated_at = None
        self._updated_at = ahora_utc_sin_zona()

    @property
    def handicap_pide_atencion(self) -> bool:
        """
        Si su hándicap es UNA de las cosas que le esperan («Requiere tu atención» y
        el número del icono, ADR-063): no tiene ninguno, o tiene encendido el aviso
        de la ficha federativa. Las dos a la vez cuentan una sola vez.
        """
        return self._handicap is None or self.rfeg_record_pending

    def federacion_lo_encontro(self) -> None:
        """La federación dio su hándicap: el aviso de la ficha ya no tiene sentido."""
        self._rfeg_notice = None

    def federacion_no_lo_encontro(self, *, a_peticion_suya: bool) -> None:
        """
        La federación contestó y no le tiene: se enciende el aviso fijo «Confirma tu
        ficha federativa» (decidido el 23 dic 2026).

        Solo a cuentas de España. Si él dijo «No estoy federado», un refresco
        automático no se lo vuelve a encender (no aparecerá nunca, y sería un aviso
        para siempre); sí cuando es él quien pulsa actualizar y sigue sin aparecer.
        Nunca se llama cuando la federación no responde: eso no dice nada de él.

        Args:
            a_peticion_suya: True si lo ha pedido él (el botón del perfil); False
                en los refrescos automáticos
        """
        if not self.es_de_la_federacion:
            return
        if self._rfeg_notice == AVISO_APAGADO and not a_peticion_suya:
            return
        self._rfeg_notice = AVISO_PENDIENTE

    def declara_no_federado(self) -> None:
        """«No estoy federado»: apaga el aviso de la ficha hasta que cambie su nombre o lo pida."""
        self._rfeg_notice = AVISO_APAGADO
        self._updated_at = ahora_utc_sin_zona()

    @classmethod
    def create(
        cls,
        first_name: str,
        last_name: str,
        email_str: str,
        plain_password: str,
        country_code_str: str | None = None,
        is_admin: bool = False,
        gender: Gender | None = None,
        language: Language | None = None,
    ) -> "User":
        """
        Factory method para crear usuario con Value Objects.

        Args:
            first_name: Nombre del usuario
            last_name: Apellido del usuario
            email_str: Email en formato string
            plain_password: Password en texto plano
            country_code_str: Código ISO del país (opcional, ej: "ES", "FR")
            is_admin: Si el usuario tiene privilegios de administrador (default: False)
            gender: Género del usuario (opcional, MALE/FEMALE)
            language: El idioma de la web al darse de alta (opcional, ADR-064)

        Returns:
            User: Nueva instancia con ID generado y Value Objects
        """
        user_id = UserId.generate()
        email = correo_de_usuario(email_str)
        password = Password.from_plain_text(plain_password)

        # Convertir country_code si existe
        country_code = CountryCode(country_code_str) if country_code_str else None

        user = cls(
            id=user_id,
            email=email,
            password=password,
            first_name=first_name,
            last_name=last_name,
            handicap=None,
            handicap_updated_at=None,
            created_at=ahora_utc_sin_zona(),
            updated_at=ahora_utc_sin_zona(),
            country_code=country_code,
            is_admin=is_admin,
            gender=gender,
            language=language,
        )

        return user

    @classmethod
    def create_from_oauth(
        cls,
        first_name: str,
        last_name: str,
        email_str: str,
        email_verified: bool = True,
        country_code_str: str | None = None,
        gender: Gender | None = None,
        language: Language | None = None,
    ) -> "User":
        """
        Factory method para crear usuario desde OAuth (sin password).

        El usuario se crea con email_verified según lo que indica el proveedor OAuth.
        No tiene password — debe vincular uno si desea login por email/password.

        Args:
            first_name: Nombre del usuario (de Google profile)
            last_name: Apellido del usuario (de Google profile)
            email_str: Email del usuario en Google
            email_verified: Si Google verificó el email (default True)
            country_code_str: Código ISO del país (opcional)
            gender: Género del usuario (opcional)
            language: El idioma de la web al darse de alta (opcional, ADR-064)

        Returns:
            User: Nueva instancia sin password
        """
        user_id = UserId.generate()
        email = correo_de_usuario(email_str)
        country_code = CountryCode(country_code_str) if country_code_str else None

        user = cls(
            id=user_id,
            email=email,
            password=None,
            first_name=first_name,
            last_name=last_name,
            handicap=None,
            handicap_updated_at=None,
            created_at=ahora_utc_sin_zona(),
            updated_at=ahora_utc_sin_zona(),
            email_verified=email_verified,
            country_code=country_code,
            gender=gender,
            language=language,
        )

        return user

    def confirm_email_ownership(self) -> None:
        """
        Da el correo por verificado, sin token: alguien demostró que es suyo por otro
        camino (un Google que lo verificó, o el enlace de restablecer que llegó a su
        buzón). Solo actúa si aún no lo estaba.
        """
        if not self.email_verified:
            self._email_verified = True
            self._verification_token = None
            self._verification_token_expires_at = None
            self._updated_at = ahora_utc_sin_zona()

    def claim_with_verified_oauth(self, *, language: Language | None) -> bool:
        """
        Un proveedor que verificó el correo se queda una cuenta SIN verificar.

        Esa cuenta la pudo crear cualquiera con este correo (pre-captura): su
        contraseña nunca se demostró del dueño del correo, así que se quita, y la
        cuenta queda verificada. El que llama cierra sus sesiones. El dueño puede
        ponerse contraseña con «Olvidé mi contraseña». Las preferencias que puso quien
        la creó tampoco valen (ADR-064): el idioma pasa a ser el de este acceso (o
        ninguno) y la zona se quita.

        Returns:
            True si se la quedó; False si ya estaba verificada (no cambia nada)
        """
        if self.email_verified:
            return False
        self._password = None
        # Un «Olvidé mi contraseña» de antes del cambio de manos, tampoco, ni un
        # cambio de correo que pidiera quien la creó
        self._password_reset_token = None
        self._reset_token_expires_at = None
        self.cancel_email_change()
        self._language = language
        self._time_zone = None
        # Tampoco la ficha federativa que confirmara quien creó la cuenta: con ella todos
        # los refrescos le pondrían por licencia el hándicap de otra persona (ADR-070)
        self._rfeg_licence = None
        self._rfeg_notice = None
        self.confirm_email_ownership()
        return True

    def update_profile(
        self,
        first_name: str | None = None,
        last_name: str | None = None,
        country_code_str: str | None = None,
        gender: str | None = None,
        alias: str | None = None,
    ) -> None:
        """
        Actualiza la información personal del usuario (nombre, apellidos, país,
        género y alias).
        Si ningún campo cambia, no toca nada.

        El alias sigue el convenio de country_code y gender: `None` significa
        "no se ha enviado" y la cadena vacía "quítamelo", que devuelve al
        usuario a su nombre real.
        """
        self._validate_profile_update(first_name, last_name, country_code_str, gender, alias)
        (
            first_name_changed,
            last_name_changed,
            country_code_changed,
            gender_changed,
            alias_changed,
            new_country_code,
            new_gender,
            new_alias,
        ) = self._detect_profile_changes(first_name, last_name, country_code_str, gender, alias)

        if (
            not first_name_changed
            and not last_name_changed
            and not country_code_changed
            and not gender_changed
            and not alias_changed
        ):
            return

        # `*_changed` ya exige que el valor no sea None; repetirlo aquí no cambia nada y
        # deja que mypy lo compruebe
        if first_name_changed and first_name is not None:
            self._first_name = first_name
        if last_name_changed and last_name is not None:
            self._last_name = last_name
        if country_code_changed:
            self._country_code = new_country_code
        # Con otro nombre la federación puede encontrarle, y fuera de España no se
        # le busca: lo que se supiera del aviso de la ficha deja de valer. Se
        # volverá a encender solo si le buscan y sigue sin aparecer
        if first_name_changed or last_name_changed or country_code_changed:
            self._rfeg_notice = None
        if gender_changed:
            self._gender = new_gender
        if alias_changed:
            self._alias = new_alias

        self._updated_at = ahora_utc_sin_zona()

    # Cuánto vale el enlace que confirma un correo nuevo
    HORAS_PARA_CONFIRMAR_EL_CORREO = 24

    def request_email_change(self, new_email: str, ahora: datetime) -> str:
        """
        Pide cambiar el correo: el nuevo queda pendiente y la cuenta sigue con el de
        antes (y verificada, si lo estaba) hasta confirmarlo desde la dirección nueva.

        Pedir otro sustituye al pendiente: su token deja de valer.

        Returns:
            El token del enlace que va al correo nuevo

        Raises:
            ValueError: si es el mismo correo que ya tiene
        """
        nuevo = correo_de_usuario(new_email)
        if self.email is not None and nuevo == self.email:
            raise ValueError("El correo nuevo es el mismo que el actual")
        token = secrets.token_urlsafe(32)
        self._pending_email = str(nuevo.value)
        # Con hash: quien lea la BD no puede confirmar el cambio (auditoría OWASP)
        self._pending_email_token = hash_del_enlace(token)
        self._pending_email_expires_at = ahora + timedelta(
            hours=self.HORAS_PARA_CONFIRMAR_EL_CORREO
        )
        self._updated_at = ahora_utc_sin_zona()
        return token

    def pending_email_token_matches(self, token: str) -> bool:
        """Si hay cambio pendiente y el token es el de su enlace (sin mirar la hora)."""
        guardado = self.pending_email_token
        if self._pending_email is None or not guardado:
            return False
        # En bytes: compare_digest con un str no ASCII lanzaba (un 500)
        return secrets.compare_digest(guardado.encode(), hash_del_enlace(token or "").encode())

    def confirm_email_change(self, token: str, ahora: datetime) -> None:
        """
        Confirma el correo pendiente con el token de su enlace: pasa a ser el de la
        cuenta, verificado. Un «Olvidé mi contraseña» pedido para el de antes no vale.

        Raises:
            EmailChangeInvalidError: si no hay ese cambio pendiente (otro token)
            EmailChangeExpiredError: si caducó (y se anula)
        """
        pendiente = self._pending_email
        if pendiente is None or not self.pending_email_token_matches(token):
            raise EmailChangeInvalidError("No pending email change with that token")
        if self.pending_email_expires_at is None or ahora > self.pending_email_expires_at:
            self.cancel_email_change()
            raise EmailChangeExpiredError("The pending email change expired")
        self._email = Email(pendiente)
        self._email_verified = True
        self._verification_token = None
        self._verification_token_expires_at = None
        self._password_reset_token = None
        self._reset_token_expires_at = None
        self.cancel_email_change()

    def cancel_email_change(self) -> None:
        """Anula el cambio de correo pendiente: su enlace deja de valer."""
        self._pending_email = None
        self._pending_email_token = None
        self._pending_email_expires_at = None
        self._updated_at = ahora_utc_sin_zona()

    def change_password(self, new_password: str | Password) -> None:
        """
        Cambia el password del usuario.

        Args:
            new_password: Nuevo password en texto plano, o ya calculado con
                `Password.from_plain_text` (BE #283: el bcrypt se hace fuera de la
                transacción y aquí no se repite). Otro Password lanza ValueError

        Raises:
            ValueError: Si el password no es válido
        """
        self._password = _como_password(new_password)
        self._updated_at = ahora_utc_sin_zona()

    def generate_verification_token(self, ahora: datetime | None = None) -> str:
        """
        Genera el enlace de verificación del correo: vale 48 horas (fase 3, C1).

        Se guarda su SHA-256, nunca el token (C3): quien lea la BD no puede verificar.

        Args:
            ahora: La hora de referencia (por defecto, la de ahora)

        Returns:
            str: El token en claro, para el enlace del correo
        """
        token = secrets.token_urlsafe(32)
        self.set_verification_token(token, ahora=ahora)
        self._updated_at = ahora_utc_sin_zona()
        return token

    def set_verification_token(self, token: str, ahora: datetime | None = None) -> None:
        """
        Apunta un token de verificación ya generado: su hash y 48 horas.

        A diferencia de `generate_verification_token()`, no genera el token ni toca
        `updated_at`. Existe para el reenvío, que genera el token, lo envía y solo
        DESPUÉS, si el correo salió, lo guarda con esto (`EnvioDeLaVerificacion`): si el
        envío falla, el enlace de antes sigue valiendo.

        Args:
            token: Token de verificación generado previamente
            ahora: La hora de referencia (por defecto, la de ahora)
        """
        self._verification_token = hash_del_enlace(token)
        self._verification_token_expires_at = (
            ahora or ahora_utc_sin_zona()
        ) + VERIFICATION_TOKEN_LIFETIME

    def verify_email(self, token: str, ahora: datetime | None = None) -> bool:
        """
        Verifica el email del usuario usando el token proporcionado.

        Args:
            token: Token de verificación
            ahora: La hora de referencia (por defecto, la de ahora)

        Returns:
            bool: True si la verificación fue exitosa

        Raises:
            VerificationTokenExpiredError: Si el token es el suyo pero pasaron 48 horas
            ValueError: Si el email ya está verificado o el token es inválido (otro, o
                uno guardado en claro antes del cambio, o uno sin caducidad)
        """
        if self.email_verified:
            raise ValueError("El email ya está verificado")

        guardado = self.verification_token
        if not guardado or not secrets.compare_digest(
            guardado.encode(), hash_del_enlace(token or "").encode()
        ):
            raise ValueError("Token de verificación inválido")
        caduca = self.verification_token_expires_at
        if caduca is None:
            # Sin caducidad no se da por bueno (no lo escribe ningún camino actual)
            raise ValueError("Token de verificación inválido")
        if (ahora or ahora_utc_sin_zona()) > caduca:
            raise VerificationTokenExpiredError()

        # Token válido - proceder con verificación
        self._email_verified = True
        self._verification_token = None
        self._verification_token_expires_at = None
        self._updated_at = ahora_utc_sin_zona()

        return True

    def reserva_el_aviso_de_registro(self, ahora: datetime) -> bool:
        """
        Reserva el aviso al dueño de que alguien se registró con su correo (fase 3, B2):
        como mucho uno cada 24 horas por cuenta. Si cabe, apunta la hora.

        Returns:
            True si toca avisar (y queda apuntado); False si ya se avisó en las 24 h
        """
        ultimo = self._register_attempt_notice_at
        if ultimo is not None and ahora - ultimo < REGISTER_ATTEMPT_NOTICE_INTERVAL:
            return False
        self._register_attempt_notice_at = ahora
        return True

    def reinicia_el_cupo_de_reset(self) -> None:
        """
        Pone a cero el cupo de correos de restablecer (fase 3, M-2): la cuenta acaba de
        demostrar que es suya (inicio de sesión o restablecimiento con éxito).
        """
        self._password_reset_emails_in_window = 0
        self._password_reset_window_started_at = None

    def cuenta_un_correo_de_reset(self, ahora: datetime) -> bool:
        """
        Cuenta un correo de restablecer contra el cupo de la cuenta (fase 3, H2): 10 en
        24 horas, vengan de la red que vengan. La ventana empieza en el primero.

        Returns:
            True si cabe (y queda contado); False si la cuenta agotó el cupo
        """
        inicio = self._password_reset_window_started_at
        if inicio is None or ahora - inicio >= PASSWORD_RESET_EMAILS_WINDOW:
            self._password_reset_window_started_at = ahora
            self._password_reset_emails_in_window = 0
        if self._password_reset_emails_in_window >= MAX_PASSWORD_RESET_EMAILS_PER_DAY:
            return False
        self._password_reset_emails_in_window += 1
        return True

    def is_email_verified(self) -> bool:
        """
        Verifica si el email del usuario ha sido confirmado.

        Returns:
            bool: True si el email está verificado
        """
        return self.email_verified

    # === Código para borrar la cuenta (sin contraseña, 1 dic 2026) ===

    @property
    def deletion_code_hash(self) -> str | None:
        """El bcrypt del código de borrado pedido, o None."""
        return self._deletion_code_hash

    @property
    def deletion_code_expires_at(self) -> datetime | None:
        """Hasta cuándo vale el código de borrado."""
        return self._deletion_code_expires_at

    @property
    def deletion_code_attempts(self) -> int:
        """Los fallos con el código de borrado vigente."""
        return self._deletion_code_attempts or 0

    def guarda_el_codigo_de_borrado(self, hash_del_codigo: str, ahora: datetime) -> None:
        """
        Guarda el hash de un código nuevo: vale 15 minutos, con los fallos a cero.
        Sustituye al anterior, que deja de valer.
        """
        self._deletion_code_hash = hash_del_codigo
        self._deletion_code_expires_at = ahora + DELETION_CODE_LIFETIME
        self._deletion_code_attempts = 0
        self._updated_at = ahora_utc_sin_zona()

    def codigo_de_borrado_vigente(self, ahora: datetime) -> str | None:
        """El hash del código si hay uno en plazo; si no, None."""
        if not self._deletion_code_hash or not self._deletion_code_expires_at:
            return None
        if ahora > self._deletion_code_expires_at:
            return None
        return self._deletion_code_hash

    def gasta_el_codigo_de_borrado(self, hash_comprobado: str, ahora: datetime) -> bool:
        """
        Gasta el código si sigue siendo ese y está en plazo: no vale una segunda vez.

        Recibe el hash que se comprobó (fuera de la transacción): si entretanto se pidió
        otro o se gastó, no es el guardado y no se gasta nada.

        Returns:
            True si se ha gastado
        """
        vigente = self.codigo_de_borrado_vigente(ahora)
        if vigente is None or not secrets.compare_digest(
            vigente.encode(), hash_comprobado.encode()
        ):
            return False
        self._anula_el_codigo_de_borrado()
        return True

    def apunta_un_fallo_del_codigo(self, hash_comprobado: str) -> bool:
        """
        Suma un fallo al código si sigue siendo ese; al quinto, lo anula.

        Returns:
            True si con este fallo el código queda anulado
        """
        if not self._deletion_code_hash or not secrets.compare_digest(
            self._deletion_code_hash.encode(), hash_comprobado.encode()
        ):
            return False
        self._deletion_code_attempts = self.deletion_code_attempts + 1
        self._updated_at = ahora_utc_sin_zona()
        if self._deletion_code_attempts >= MAX_DELETION_CODE_ATTEMPTS:
            self._anula_el_codigo_de_borrado()
            return True
        return False

    def _anula_el_codigo_de_borrado(self) -> None:
        self._deletion_code_hash = None
        self._deletion_code_expires_at = None
        self._deletion_code_attempts = 0
        self._updated_at = ahora_utc_sin_zona()

    # === Código para reautenticarse sin contraseña (ADR-061): su propia casilla ===

    @property
    def reauth_code_hash(self) -> str | None:
        """El bcrypt del código de reautenticarse pedido, o None."""
        return self._reauth_code_hash

    @property
    def reauth_code_expires_at(self) -> datetime | None:
        """Hasta cuándo vale el código de reautenticarse."""
        return self._reauth_code_expires_at

    @property
    def reauth_code_attempts(self) -> int:
        """Los fallos con el código de reautenticarse vigente."""
        return self._reauth_code_attempts or 0

    def guarda_el_codigo_de_reautenticacion(self, hash_del_codigo: str, ahora: datetime) -> None:
        """Guarda el hash de un código nuevo: 10 minutos, fallos a cero; anula el anterior."""
        self._reauth_code_hash = hash_del_codigo
        self._reauth_code_expires_at = ahora + REAUTHENTICATION_CODE_LIFETIME
        self._reauth_code_attempts = 0
        self._updated_at = ahora_utc_sin_zona()

    def codigo_de_reautenticacion_vigente(self, ahora: datetime) -> str | None:
        """El hash del código si hay uno en plazo; si no, None."""
        if not self._reauth_code_hash or not self._reauth_code_expires_at:
            return None
        if ahora > self._reauth_code_expires_at:
            return None
        return self._reauth_code_hash

    def gasta_el_codigo_de_reautenticacion(self, hash_comprobado: str, ahora: datetime) -> bool:
        """
        Gasta el código si sigue siendo ese y está en plazo: una sola vez. Si entretanto se
        pidió otro o se gastó, no es el guardado y no se gasta nada.
        """
        vigente = self.codigo_de_reautenticacion_vigente(ahora)
        if vigente is None or not secrets.compare_digest(
            vigente.encode(), hash_comprobado.encode()
        ):
            return False
        self._anula_el_codigo_de_reautenticacion()
        return True

    def apunta_un_fallo_del_codigo_de_reautenticacion(self, hash_comprobado: str) -> bool:
        """Suma un fallo al código si sigue siendo ese; al quinto, lo anula."""
        if not self._reauth_code_hash or not secrets.compare_digest(
            self._reauth_code_hash.encode(), hash_comprobado.encode()
        ):
            return False
        self._reauth_code_attempts = self.reauth_code_attempts + 1
        self._updated_at = ahora_utc_sin_zona()
        if self._reauth_code_attempts >= MAX_REAUTHENTICATION_CODE_ATTEMPTS:
            self._anula_el_codigo_de_reautenticacion()
            return True
        return False

    def _anula_el_codigo_de_reautenticacion(self) -> None:
        self._reauth_code_hash = None
        self._reauth_code_expires_at = None
        self._reauth_code_attempts = 0
        self._updated_at = ahora_utc_sin_zona()

    # === El borrado que pidió Apple y espera (ADR-062) ===

    @property
    def apple_deletion_requested_at(self) -> datetime | None:
        """Cuándo avisó Apple de que borró su Apple ID, si la cuenta espera a borrarse."""
        return self._apple_deletion_requested_at

    def apunta_el_borrado_de_apple(self, ahora: datetime) -> None:
        """Apple pidió borrarla y algo la retiene: queda pendiente. Se queda la primera."""
        if self._apple_deletion_requested_at is None:
            self._apple_deletion_requested_at = ahora
            self._updated_at = ahora_utc_sin_zona()

    def olvida_el_borrado_de_apple(self) -> None:
        """Ya no se borra sola (volvió a tener forma de entrar)."""
        self._apple_deletion_requested_at = None
        self._updated_at = ahora_utc_sin_zona()

    # === Password Reset Methods ===

    def generate_password_reset_token(self, ahora: datetime | None = None) -> str:
        """
        Genera el enlace de restablecer la contraseña: vale una hora (fase 3, C2).

        Se guarda su SHA-256, nunca el token (C3). Pedir otro sustituye al anterior,
        que deja de valer.

        Args:
            ahora: La hora de referencia (por defecto, la de ahora)

        Returns:
            str: El token en claro, para el enlace del correo
        """
        token = secrets.token_urlsafe(32)
        self._password_reset_token = hash_del_enlace(token)

        now = ahora or ahora_utc_sin_zona()
        expires_at = now + PASSWORD_RESET_TOKEN_LIFETIME
        self._reset_token_expires_at = expires_at
        self._updated_at = now

        return token

    def gasta_el_enlace_de_recuperacion(self, hash_del_enlace_pedido: str | None) -> bool:
        """
        Deja sin valor el enlace de restablecer si sigue siendo ese (ADR-057: al tercer
        rechazo por «contraseña ya usada», o si la contraseña cambió entretanto).

        Recibe el hash que ya estaba guardado, no el token en claro: quien lo llama ya
        validó el enlace, y así aquí no se calcula ningún hash. Comparar con el guardado
        evita gastar uno más nuevo pedido entretanto.

        Returns:
            True si era el vigente y se ha gastado; False si no (no cambia nada)
        """
        if not self._es_el_enlace_guardado(hash_del_enlace_pedido):
            return False
        self._password_reset_token = None
        self._reset_token_expires_at = None
        self._updated_at = ahora_utc_sin_zona()
        return True

    def tiene_vigente_el_enlace(
        self, hash_del_enlace_pedido: str | None, ahora: datetime | None = None
    ) -> bool:
        """Si ese enlace (por el hash guardado) sigue siendo el suyo y está en plazo.
        Nunca lanza: sin solicitud activa, False (`can_reset_password` lanza)."""
        return bool(
            self._es_el_enlace_guardado(hash_del_enlace_pedido)
            and self.reset_token_expires_at
            and (ahora or ahora_utc_sin_zona()) <= self.reset_token_expires_at
        )

    def _es_el_enlace_guardado(self, hash_del_enlace_pedido: str | None) -> bool:
        """Si ese hash es el del enlace guardado (compare_digest: sin atajos por el
        tiempo). Sin enlace guardado, o sin hash pedido, ninguno lo es."""
        return bool(self.password_reset_token) and secrets.compare_digest(
            (self.password_reset_token or "").encode(), (hash_del_enlace_pedido or "").encode()
        )

    def can_reset_password(
        self, hash_del_enlace_pedido: str | None, ahora: datetime | None = None
    ) -> bool:
        """
        Si el enlace de restablecer vigente es ese y no ha caducado (1 hora).

        Como `tiene_vigente_el_enlace` (que nunca lanza), pero sin solicitud activa lanza.

        Recibe el hash del enlace, no el token en claro: el dominio no calcula hashes
        del token del enlace fuera de generarlo (CodeQL confundía ese hash con el de una
        contraseña). Quien lo llama pasa el que guarda la cuenta, que la encontró por él.

        Args:
            hash_del_enlace_pedido: El SHA-256 del token del enlace (`hash_del_enlace`)
            ahora: La hora de referencia (por defecto, la de ahora)

        Returns:
            bool: True si es el suyo y está en plazo

        Raises:
            InvalidResetTokenError: Si no hay ninguna solicitud de reseteo activa
        """
        if not self.password_reset_token:
            raise InvalidResetTokenError("No hay ninguna solicitud de reseteo de contraseña activa")

        # compare_digest (sin atajos por el tiempo) y la caducidad: un token guardado
        # en claro antes del cambio no es el hash de nada que llegue
        return self.tiene_vigente_el_enlace(hash_del_enlace_pedido, ahora)

    def reset_password(
        self,
        hash_del_enlace_pedido: str | None,
        new_password: str | Password,
    ) -> None:
        """
        Resetea la contraseña del usuario con el enlace vigente.

        Este método:
        1. Valida el enlace (por su hash) y su caducidad
        2. Cambia la contraseña por la nueva (hasheada con bcrypt)
        3. Invalida el enlace (uso único)

        Args:
            hash_del_enlace_pedido: El SHA-256 del token del enlace, no el token en claro
                (ver `can_reset_password`)
            new_password: Nueva contraseña en texto plano (será hasheada), o ya
                calculada con `Password.from_plain_text` (BE #283). Otra, ValueError

        Raises:
            ValueError: Si el enlace no vale, ha caducado, o la contraseña no cumple la política

        Security:
            - Validación del enlace con can_reset_password()
            - Password hasheado con bcrypt 12 rounds (OWASP ASVS V2.4.1)
            - Enlace invalidado después del primer uso (uso único)
            - Política de contraseñas aplicada por el Value Object Password

        Post-Condiciones:
            - password_reset_token = None (enlace invalidado)
            - reset_token_expires_at = None (expiración limpiada)
            - Las sesiones activas las cierra el caso de uso

        Ejemplo:
            >>> user.reset_password(
            ...     hash_del_enlace_pedido=user.password_reset_token,
            ...     new_password="NewSecure123!",
            ... )
            >>> # Password cambiado, enlace eliminado
        """
        # Validar el enlace antes de proceder
        if not self.can_reset_password(hash_del_enlace_pedido):
            raise InvalidResetTokenError()

        # Cambiar la contraseña (Password VO valida la política de seguridad); ya
        # calculada, tal cual (BE #283)
        self._password = _como_password(new_password)

        # Invalidar el token (uso único)
        self._password_reset_token = None
        self._reset_token_expires_at = None
        # Demostró que el buzón es suyo: el cupo diario de correos, a cero (M-2)
        self.reinicia_el_cupo_de_reset()

        # Actualizar timestamp
        now = ahora_utc_sin_zona()
        self._updated_at = now

    # === Account Lockout Methods ===

    def record_failed_login(
        self, ahora: datetime | None = None
    ) -> Literal["dia", "respaldo", "aviso"] | None:
        """
        Apunta un login fallido en el RESPALDO de la cuenta (BE #732, ADR-043).

        Dos contadores de todas las redes juntas:
        - la hora (FAILED_ATTEMPTS_WINDOW): al fallo 25 se avisa al dueño, y con 50
          se bloquea 30 minutos;
        - el día (FAILED_ATTEMPTS_DAY_WINDOW): con 150 se bloquea 24 horas, contra
          el ataque lento que nunca llega a 50 en una hora.
        Cada ventana empieza en su primer fallo; tras un bloqueo, el siguiente fallo
        abre una nueva (el contador se queda en el tope hasta entonces, para que el
        log del desbloqueo diga los fallos de verdad). El bloqueo solo frena a los
        dispositivos desconocidos: el fiable del dueño y Google entran igual.

        Returns:
            «dia» o «respaldo» si este fallo bloquea, «aviso» si es el 25 de la
            hora, o None.
        """
        now = ahora or ahora_utc_sin_zona()
        self._updated_at = now

        inicio = self._failed_login_window_started_at
        if (
            inicio is None
            or now - inicio >= FAILED_ATTEMPTS_WINDOW
            or self._failed_login_attempts >= MAX_FAILED_ATTEMPTS
        ):
            self._failed_login_attempts = 0
            self._failed_login_window_started_at = now
        self._failed_login_attempts += 1

        dia = self._failed_login_day_window_started_at
        if (
            dia is None
            or now - dia >= FAILED_ATTEMPTS_DAY_WINDOW
            or self._failed_login_day_attempts >= MAX_FAILED_ATTEMPTS_PER_DAY
        ):
            self._failed_login_day_attempts = 0
            self._failed_login_day_window_started_at = now
        self._failed_login_day_attempts += 1

        if self._failed_login_day_attempts >= MAX_FAILED_ATTEMPTS_PER_DAY:
            self._bloquea(now + DAY_LOCKOUT)
            return "dia"
        if self._failed_login_attempts >= MAX_FAILED_ATTEMPTS:
            self._bloquea(now + timedelta(minutes=LOCKOUT_DURATION_MINUTES))
            return "respaldo"
        if self._failed_login_attempts == FAILED_ATTEMPTS_EARLY_NOTICE:
            return "aviso"
        return None

    def _bloquea(self, hasta: datetime) -> None:
        """Bloquea el respaldo hasta `hasta`."""
        self._locked_until = hasta

    @property
    def failed_login_attempts_for_audit(self) -> int:
        """Los fallos que cuentan para la auditoría: el mayor de la hora y del día.

        Con el bloqueo de 24 horas, la hora puede llevar 3 y el día 150 (CodeRabbit).
        """
        return max(self._failed_login_attempts, self._failed_login_day_attempts)

    def is_locked(self, ahora: datetime | None = None) -> bool:
        """
        Si el RESPALDO de la cuenta está bloqueado ahora (se acaba solo a los 30 min).
        """
        if self.locked_until is None:
            return False
        return (ahora or ahora_utc_sin_zona()) < self.locked_until

    def unlock(self) -> None:
        """
        Desbloquea manualmente la cuenta (solo Admin).

        Este método:
        1. Resetea el contador de intentos fallidos a 0
        2. Elimina el timestamp de bloqueo (locked_until = None)

        Raises:
            ValueError: Si la cuenta no está bloqueada

        Security:
            - Solo accesible por Admin (lo comprueba la ruta con require_admin)
            - Quién desbloqueó queda en el log de seguridad (lo escribe el caso de uso)
            - Previene abuso de auto-desbloqueo

        Ejemplo:
            >>> user.is_locked()
            True
            >>> user.unlock()
            >>> user.is_locked()
            False
            >>> user.failed_login_attempts
            0
        """
        # Solo una cuenta bloqueada: un contador viejo de fallos no es un bloqueo
        if not self.is_locked():
            raise ValueError("La cuenta no está bloqueada")

        now = ahora_utc_sin_zona()

        # Resetear estado de bloqueo
        self._failed_login_attempts = 0
        self._locked_until = None
        self._failed_login_window_started_at = None
        self._failed_login_day_attempts = 0
        self._failed_login_day_window_started_at = None
        self._updated_at = now

    def set_is_admin(self, is_admin: bool) -> None:
        """Concede o revoca privilegios de administrador (solo desde el panel de admin)."""
        self._is_admin = is_admin
        self._updated_at = ahora_utc_sin_zona()

    # === Account Deactivation Methods (Admin) ===

    def deactivate(self) -> None:
        """
        Desactiva la cuenta del usuario (solo Admin, desde el panel de administración).

        Una cuenta desactivada no puede iniciar sesión (ver LoginUserUseCase),
        pero conserva sus datos (torneos, amistades y lo jugado en ellos).
        Es una acción reversible mediante reactivate().

        Con una excepción, decidida a sabiendas (Agustín, 26 nov 2026): mientras
        está desactivada no retiene sus PARTIDAS RÁPIDAS. Si los demás jugadores
        de una la tiran a la papelera, se borra de verdad
        (`QuickMatch.is_trashed_by_everyone`), y al reactivar la cuenta esa
        vuelta ya no estará.

        Raises:
            ValueError: Si la cuenta ya está desactivada
        """
        if not self._is_active:
            raise ValueError("Account is already deactivated")

        now = ahora_utc_sin_zona()
        self._is_active = False
        self._updated_at = now

    def reactivate(self) -> None:
        """
        Reactiva una cuenta previamente desactivada por un admin.

        Raises:
            AccountAnonymizedError: Si se anonimizó al borrarla (no tiene vuelta atrás)
            ValueError: Si la cuenta ya está activa
        """
        if self.is_anonymized:
            # Sus datos ya no están: no hay cuenta que devolver (2 dic 2026)
            raise AccountAnonymizedError("An anonymized account cannot be reactivated")
        if self._is_active:
            raise ValueError("Account is already active")

        now = ahora_utc_sin_zona()
        self._is_active = True
        self._updated_at = now

    # === Preferencias: idioma y zona horaria (ADR-064) ===

    @property
    def language(self) -> Language | None:
        """El idioma de la cuenta, o None si no lo ha guardado (cuentas de antes)."""
        return self._language

    @property
    def time_zone(self) -> TimeZone | None:
        """Su zona horaria, o None si no la ha guardado (cuentas de antes)."""
        return self._time_zone

    def update_preferences(
        self, language: Language | None = None, time_zone: TimeZone | None = None
    ) -> None:
        """
        Cambia las preferencias que lleguen; None deja la que tenía (no la borra).

        Raises:
            ValueError: Si no llega ninguna
            AccountAnonymizedError: Si la cuenta está borrada
        """
        # Defensa en profundidad: el cuerpo de la ruta ya lo exige (UpdatePreferencesBodyDTO)
        if language is None and time_zone is None:
            raise ValueError("At least one preference (language or time_zone) is required")
        if self.is_anonymized:
            raise AccountAnonymizedError("The account is anonymized")
        if language is not None:
            self._language = language
        if time_zone is not None:
            self._time_zone = time_zone
        self._updated_at = ahora_utc_sin_zona()

    # === Anonimizar al borrar (2 dic 2026, ADR-059) ===

    @property
    def anonymized_at(self) -> datetime | None:
        """Cuándo se anonimizó al borrarla, o None si no se ha borrado."""
        return self._anonymized_at

    @property
    def is_anonymized(self) -> bool:
        """Si es una cuenta borrada: «Jugador eliminado», sin datos personales."""
        return self._anonymized_at is not None

    def anonimiza(self, ahora: datetime) -> None:
        """
        Borra los datos personales de la fila y deja la cuenta como «Jugador eliminado»,
        inactiva para siempre: lo jugado con los demás sigue apuntando a ella (2 dic 2026).

        Se quedan el id, las fechas de alta y los Términos aceptados (su prueba vive aparte,
        en `terms_acceptances`). Las tablas con datos personales que cuelgan de la cuenta
        (sesiones, fotos, amistades...) las borra quien llama, en la misma transacción.

        Raises:
            AccountAnonymizedError: Si ya estaba anonimizada
        """
        if self.is_anonymized:
            raise AccountAnonymizedError("The account is already anonymized")
        self._first_name = NOMBRE_ANONIMO
        self._last_name = APELLIDO_ANONIMO
        self._alias = None
        self._email = correo_anonimo(self._id)
        self._email_verified = False
        self._password = None
        self._handicap = None
        self._handicap_updated_at = None
        self._rfeg_licence = None
        self._rfeg_notice = None
        self._country_code = None
        self._gender = None
        self._share_activity = False
        self._feed_last_seen_at = None
        self._avatar_source = AvatarSource.NONE
        self._avatar_preset_id = None
        self._active_avatar_upload_id = None
        # Los enlaces y códigos que pudiera tener pendientes, y su rastro
        self._verification_token = None
        self._verification_token_expires_at = None
        self._password_reset_token = None
        self._reset_token_expires_at = None
        self._password_reset_emails_in_window = 0
        self._password_reset_window_started_at = None
        self._register_attempt_notice_at = None
        self._pending_email = None
        self._pending_email_token = None
        self._pending_email_expires_at = None
        self._failed_login_attempts = 0
        self._locked_until = None
        self._failed_login_window_started_at = None
        self._failed_login_notice_at = None
        self._failed_login_day_attempts = 0
        self._failed_login_day_window_started_at = None
        self._deletion_code_hash = None
        self._deletion_code_expires_at = None
        self._deletion_code_attempts = 0
        self._reauth_code_hash = None
        self._reauth_code_expires_at = None
        self._reauth_code_attempts = 0
        self._apple_deletion_requested_at = None
        # Sus preferencias también: nada que diga dónde vive ni qué habla (ADR-064)
        self._language = None
        self._time_zone = None
        self._is_admin = False
        self._is_active = False
        self._anonymized_at = ahora
        self._updated_at = ahora

    def __str__(self) -> str:
        """Representación string del usuario (sin mostrar password)."""
        return f"User(id={self.id}, email={self.email}, name={self.get_full_name()})"
