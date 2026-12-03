"""
Email Service - Infrastructure Layer

Los correos de la app: su texto y su HTML. El envío lo hace `envio_de_correo`
(Mailgun, con Resend y Brevo de respaldo, o Mailpit en el Kind).
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from src.config.settings import settings
from src.shared.domain.services.email_masking import mask_email
from src.shared.infrastructure.email.email_layout import (
    Boton,
    Dibujo,
    Ingles,
    aviso,
    cita,
    correo,
    frase,
    negrita,
    parrafo,
    recuadro,
)
from src.shared.infrastructure.email.envio_de_correo import (
    CorreoSaliente,
    EnvioConRespaldo,
    envio_de_la_app,
)
from src.shared.infrastructure.http.dominio_de_las_cookies import (
    web_de_la_peticion,
    web_principal,
)

logger = logging.getLogger(__name__)

MINUTOS_POR_HORA = 60


_CAMBIALA_YA = "Cambia tu contraseña ahora: alguien puede estar usando tu cuenta."
_CHANGE_IT_NOW = "Change your password now: someone may be using your account."


@dataclass(frozen=True)
class _TextosDelAviso:
    """Los textos del aviso de un proveedor vinculado o desvinculado, ES y EN."""

    titulo: str
    title: str
    hecho: str
    done: str
    que_hacer: str
    what_to_do: str


def _enumera(nombres: Sequence[str], y: str) -> str:
    """«Google», «Google y Apple», «A, B y C» (con «and» en inglés)."""
    if len(nombres) == 1:
        return nombres[0]
    return f"{', '.join(nombres[:-1])} {y} {nombres[-1]}"


def _frase_de_desvinculados(proveedores: Sequence[str]) -> tuple[str, str]:
    """
    La frase de los proveedores quitados al restablecer, en español y en inglés; vacías
    si no se quitó ninguno. Con uno, la de siempre («tu cuenta de Google»).
    """
    nombres = [p for p in dict.fromkeys(proveedores) if p]
    if not nombres:
        return "", ""
    if len(nombres) == 1:
        return (
            f"También hemos desvinculado tu cuenta de {nombres[0]}. Si la usabas para entrar, "
            "vuelve a vincularla desde tu perfil.",
            f"We also unlinked your {nombres[0]} account. If you used it to sign in, link it "
            "again from your profile.",
        )
    return (
        f"También hemos desvinculado tus cuentas de {_enumera(nombres, 'y')}. Si las usabas "
        "para entrar, vuelve a vincularlas desde tu perfil.",
        f"We also unlinked your {_enumera(nombres, 'and')} accounts. If you used them to sign "
        "in, link them again from your profile.",
    )


def _web() -> str:
    """
    El front de quien actúa, para los correos sobre su propia cuenta (ADR-055): quien
    pide restablecer la contraseña en un sitio recibe el enlace a ese sitio.
    """
    return web_de_la_peticion(settings.FRONTEND_URL)


def _web_principal() -> str:
    """
    El front principal, para los correos que recibe otra persona: invitaciones,
    amistad y hándicaps (Agustín, 25 nov 2026). Quien invita desde un sitio no decide
    por cuál entra el invitado.
    """
    return web_principal(settings.FRONTEND_URL)


class EmailService:
    """
    Implementación de IEmailService usando Mailgun.

    Esta es una implementación concreta del puerto IEmailService.
    Puede ser reemplazada por otras implementaciones (SendGrid, AWS SES, etc.)
    sin afectar a la capa de aplicación.
    """

    def __init__(self, envio: EnvioConRespaldo | None = None):
        """Con el envío de la configuración, salvo el que se pase (tests)."""
        self._envio = envio or envio_de_la_app()

    async def send_verification_email(
        self, to_email: str, user_name: str, verification_token: str
    ) -> bool:
        """
        Envía un email de verificación al usuario.

        Args:
            to_email: Email del destinatario
            user_name: Nombre del usuario
            verification_token: Token de verificación

        Returns:
            bool: True si el email se envió correctamente, False en caso contrario
        """
        safe_user_name = self._sanitize_name(user_name)

        verification_link = f"{_web()}/verify-email?token={verification_token}"

        subject = f"Bienvenido a Comeback Golf, {safe_user_name}! | Welcome to Comeback Golf!"

        text_body = f"""
Hola {safe_user_name},

¡Bienvenido a Comeback Golf!

Para completar tu registro, por favor confirma tu dirección de correo electrónico haciendo clic en el siguiente enlace (válido durante 48 horas):

{verification_link}

¿No has creado tú esta cuenta? Ignora este correo y no pulses el enlace.

Saludos,
El equipo de Comeback Golf

---

Hello {safe_user_name},

Welcome to Comeback Golf!

To complete your registration, please confirm your email address by clicking on the following link (valid for 48 hours):

{verification_link}

Didn't create this account? Just ignore this email and don't click the link.

Best regards,
The Comeback Golf Team
        """

        html_body = correo(
            web=_web(),
            resumen="Confirma tu correo para activar tu cuenta · Confirm your email to activate your account",
            etiqueta="Bienvenida",
            dibujo=Dibujo.GUANTE,
            titulo="Confirma tu correo y empieza a jugar",
            cuerpo=[
                parrafo(
                    "Hola ",
                    negrita(safe_user_name),
                    ", gracias por registrarte en Comeback Golf. Solo falta un paso: "
                    "confirma que este correo es tuyo para activar la cuenta. El enlace vale "
                    "durante 48 horas.",
                ),
                aviso("¿No has creado tú esta cuenta? Ignora este correo y no pulses el botón."),
            ],
            boton=Boton("Confirmar mi correo", verification_link),
            ingles=Ingles(
                frase(
                    "Hi ",
                    negrita(safe_user_name),
                    ", confirm your email within 48 hours to activate your Comeback Golf account. ",
                    negrita("Didn't create this account? "),
                    "Just ignore this email and don't click the button.",
                ),
                Boton("Confirm my email", verification_link),
            ),
            pie="Te llega porque alguien se ha registrado con este correo en Comeback Golf. "
            "You're receiving this because someone signed up with this email at Comeback Golf.",
        )

        return await self._send_email(
            to=f'"{safe_user_name}" <{to_email}>',  # RFC 5322 format with quotes
            subject=subject,
            text=text_body,
            html=html_body,
        )

    async def _send_email(
        self,
        to: str,
        subject: str,
        text: str,
        html: str | None = None,
        puede_ir_por_brevo: bool = False,
    ) -> bool:
        """Lo manda; True si salió (ver `envio_de_correo`).

        `puede_ir_por_brevo=True` solo en los correos sin token que no son de seguridad:
        Brevo reescribe los enlaces por su servidor (7 nov 2026).
        """
        return await self._envio.send(
            CorreoSaliente(
                to=to,
                subject=subject,
                text=text,
                html=html,
                puede_ir_por_brevo=puede_ir_por_brevo,
            )
        )

    async def send_password_reset_email(
        self, to_email: str, reset_link: str, user_name: str
    ) -> bool:
        """
        Envía un email con enlace para resetear contraseña.

        Bilingüe (ES/EN), con la plantilla común de los correos (BE #389).
        """
        safe_user_name = self._sanitize_name(user_name)

        subject = "Resetea tu contraseña - Comeback Golf | Reset your password"

        text_body = f"""
Hola {safe_user_name},

Hemos recibido una solicitud para resetear la contraseña de tu cuenta en Comeback Golf.

Para establecer una nueva contraseña, haz clic en el siguiente enlace (válido durante 1 hora):

{reset_link}

Si no solicitaste este cambio, puedes ignorar este mensaje. Tu contraseña actual seguirá siendo válida.

Por seguridad, todas tus sesiones activas serán cerradas al cambiar la contraseña.

Saludos,
El equipo de Comeback Golf

---

Hello {safe_user_name},

We received a request to reset the password for your Comeback Golf account.

To set a new password, click on the following link (valid for 1 hour):

{reset_link}

If you did not request this change, you can safely ignore this message. Your current password will remain valid.

For security, all your active sessions will be closed when you change your password.

Best regards,
The Comeback Golf Team
        """

        html_body = correo(
            web=_web(),
            resumen="Restablece tu contraseña · Reset your password",
            etiqueta="Seguridad",
            dibujo=Dibujo.GORRA,
            titulo="Restablece tu contraseña",
            cuerpo=[
                parrafo(
                    "Hola ",
                    negrita(safe_user_name),
                    ", hemos recibido una petición para restablecer la contraseña de tu cuenta.",
                ),
                parrafo(
                    "El enlace vale durante 1 hora. Al cambiar la contraseña se cierran "
                    "todas tus sesiones abiertas."
                ),
                parrafo(
                    "Si no lo has pedido tú, ignora este correo: tu contraseña actual sigue valiendo.",
                    pequeno=True,
                ),
            ],
            boton=Boton("Restablecer mi contraseña", reset_link),
            ingles=Ingles(
                frase(
                    "Hi ",
                    negrita(safe_user_name),
                    ", use this link within 1 hour to set a new password. "
                    "If you didn't ask for it, ignore this email.",
                ),
                Boton("Reset my password", reset_link),
            ),
            pie="Te llega porque alguien pidió restablecer la contraseña de esta cuenta. "
            "You get this because a password reset was requested for this account.",
        )

        return await self._send_email(to_email, subject, text_body, html_body)

    async def send_password_changed_notification(
        self, to_email: str, user_name: str, providers_unlinked: Sequence[str] = ()
    ) -> bool:
        """
        Envía un email notificando que la contraseña fue cambiada exitosamente.

        Bilingüe (ES/EN), con la plantilla común de los correos (BE #389). Con
        `providers_unlinked` (los nombres, «Google», «Apple»), una frase más: restablecer
        una cuenta verificada le quita sus proveedores, y el aviso aparte de «Google
        desvinculado» parecía una intrusión (Agustín, 8 nov 2026).
        """
        safe_user_name = self._sanitize_name(user_name)
        google_es, google_en = _frase_de_desvinculados(providers_unlinked)
        hay_desvinculados = bool(google_es)
        google_texto_es = f"\n\n{google_es}" if hay_desvinculados else ""
        google_texto_en = f"\n\n{google_en}" if hay_desvinculados else ""

        subject = "Tu contraseña ha sido cambiada - Comeback Golf | Your password has been changed"

        text_body = f"""
Hola {safe_user_name},

Te confirmamos que la contraseña de tu cuenta en Comeback Golf ha sido cambiada exitosamente.

Por seguridad, hemos cerrado todas tus sesiones activas. Necesitarás iniciar sesión nuevamente con tu nueva contraseña.{google_texto_es}

Si NO realizaste este cambio, tu cuenta podría estar comprometida. Por favor, contacta a nuestro equipo de soporte inmediatamente.

Saludos,
El equipo de Comeback Golf

---

Hello {safe_user_name},

We confirm that the password for your Comeback Golf account has been successfully changed.

For security, we have closed all your active sessions. You will need to log in again with your new password.{google_texto_en}

If you did NOT make this change, your account may be compromised. Please contact our support team immediately.

Best regards,
The Comeback Golf Team
        """

        restablecer = f"{_web()}/forgot-password"
        html_body = correo(
            web=_web(),
            resumen="La contraseña de tu cuenta ha cambiado · Your password was changed",
            etiqueta="Seguridad",
            dibujo=Dibujo.BUNKER,
            titulo="Tu contraseña ha cambiado",
            cuerpo=[
                parrafo(
                    "Hola ",
                    negrita(safe_user_name),
                    ", la contraseña de tu cuenta acaba de cambiar. Por seguridad hemos "
                    "cerrado todas tus sesiones: vuelve a entrar con la nueva.",
                ),
                *([parrafo(google_es)] if hay_desvinculados else []),
                aviso(
                    negrita("¿No has sido tú? "),
                    "Restablece la contraseña ahora: alguien puede estar usando tu cuenta.",
                ),
            ],
            boton=Boton("Restablecer la contraseña", restablecer),
            ingles=Ingles(
                frase(
                    negrita("Your password was changed"),
                    " and all your sessions were closed. "
                    + (f"{google_en} " if hay_desvinculados else "")
                    + "If it wasn't you, reset it now.",
                ),
                Boton("Reset my password", restablecer),
            ),
            pie="Este aviso se envía siempre que cambia la contraseña. "
            "We always send this when the password changes.",
        )

        return await self._send_email(to_email, subject, text_body, html_body)

    async def send_email_change_confirmation(
        self, to_email: str, user_name: str, token: str
    ) -> bool:
        """
        El enlace que confirma el correo nuevo (#749), al correo NUEVO. Hasta pulsarlo
        (desde la sesión de la cuenta, en 24 horas), la cuenta sigue con el de antes.
        """
        safe_user_name = self._sanitize_name(user_name)
        enlace = f"{_web()}/confirm-email-change?token={token}"
        subject = "Confirma tu correo nuevo - Comeback Golf | Confirm your new email"
        text_body = f"""
Hola {safe_user_name},

Has pedido usar esta dirección en tu cuenta de Comeback Golf. Para confirmarla, abre
este enlace con tu sesión iniciada (caduca en 24 horas):

{enlace}

Hasta que lo hagas, tu cuenta sigue con su correo de antes. Si no lo has pedido tú,
ignora este correo.

---

Hello {safe_user_name},

You asked to use this address in your Comeback Golf account. To confirm it, open
this link while signed in (it expires in 24 hours):

{enlace}

Until then your account keeps its previous email. If you didn't ask for this, ignore it.
        """
        html_body = correo(
            web=_web(),
            resumen="Confirma tu correo nuevo · Confirm your new email",
            etiqueta="Seguridad",
            dibujo=Dibujo.GORRA,
            titulo="Confirma tu correo nuevo",
            cuerpo=[
                parrafo(
                    "Hola ",
                    negrita(safe_user_name),
                    ", has pedido usar esta dirección en tu cuenta. Confírmala con tu "
                    "sesión iniciada: el enlace caduca en 24 horas.",
                ),
                aviso(
                    negrita("Hasta entonces "),
                    "tu cuenta sigue con su correo de antes. Si no lo has pedido tú, "
                    "ignora este correo.",
                ),
            ],
            boton=Boton("Confirmar el correo", enlace),
            ingles=Ingles(
                frase(
                    negrita("Confirm your new email"),
                    " while signed in. The link expires in 24 hours.",
                ),
                Boton("Confirm my email", enlace),
            ),
            pie="Lo enviamos porque se pidió cambiar el correo de una cuenta a esta "
            "dirección. We sent this because this address was requested for an account.",
        )
        return await self._send_email(to_email, subject, text_body, html_body)

    async def send_email_change_requested_notice(
        self, to_email: str, user_name: str, new_email: str
    ) -> bool:
        """
        El aviso, al correo de ANTES, de que se ha pedido cambiarlo (#749). El nuevo va
        tapado: el aviso puede leerlo quien no es el dueño de esa dirección nueva.
        """
        safe_user_name = self._sanitize_name(user_name)
        nuevo = mask_email(new_email)
        restablecer = f"{_web()}/forgot-password"
        subject = "Se ha pedido cambiar tu correo - Comeback Golf | Email change requested"
        text_body = f"""
Hola {safe_user_name},

Se ha pedido cambiar el correo de tu cuenta de Comeback Golf a {nuevo}. No cambiará
hasta que se confirme desde esa dirección.

Si no has sido tú, cambia tu contraseña: {restablecer}

---

Hello {safe_user_name},

Someone asked to change your Comeback Golf account email to {nuevo}. It won't change
until it is confirmed from that address.

If it wasn't you, change your password: {restablecer}
        """
        html_body = correo(
            web=_web(),
            resumen="Se ha pedido cambiar tu correo · Email change requested",
            etiqueta="Seguridad",
            dibujo=Dibujo.BUNKER,
            titulo="Se ha pedido cambiar tu correo",
            cuerpo=[
                parrafo(
                    "Hola ",
                    negrita(safe_user_name),
                    ", se ha pedido cambiar el correo de tu cuenta a ",
                    negrita(nuevo),
                    ". No cambiará hasta que se confirme desde esa dirección.",
                ),
                aviso(
                    negrita("¿No has sido tú? "),
                    "Cambia tu contraseña ahora: alguien puede estar usando tu cuenta.",
                ),
            ],
            boton=Boton("Cambiar la contraseña", restablecer),
            ingles=Ingles(
                frase(
                    negrita("Someone asked to change your email"),
                    f" to {nuevo}. If it wasn't you, change your password.",
                ),
                Boton("Change my password", restablecer),
            ),
            pie="Este aviso se envía siempre que se pide cambiar el correo. "
            "We always send this when an email change is requested.",
        )
        return await self._send_email(to_email, subject, text_body, html_body)

    async def send_google_account_notice(self, to_email: str, user_name: str, linked: bool) -> bool:
        """El aviso de un Google vinculado o desvinculado (BE #753)."""
        if linked:
            textos = _TextosDelAviso(
                titulo="Google vinculado a tu cuenta",
                title="Google linked to your account",
                hecho="se ha vinculado una cuenta de Google a tu cuenta: con ella se puede entrar.",
                done="a Google account was linked to your account: it can be used to sign in.",
                # Restablecer la contraseña también quita ese Google (BE #753)
                que_hacer="Restablece tu contraseña: también quitará ese Google.",
                what_to_do="Reset your password: it will also remove that Google.",
            )
        else:
            textos = _TextosDelAviso(
                titulo="Google desvinculado de tu cuenta",
                title="Google unlinked from your account",
                hecho="se ha desvinculado la cuenta de Google de tu cuenta.",
                done="the Google account was unlinked from your account.",
                que_hacer=_CAMBIALA_YA,
                what_to_do=_CHANGE_IT_NOW,
            )
        return await self._aviso_del_vinculo(to_email, user_name, "Google", textos)

    async def send_apple_account_notice(self, to_email: str, user_name: str, linked: bool) -> bool:
        """El aviso de un ID de Apple vinculado o desvinculado (BE #753, ADR-060)."""
        if linked:
            textos = _TextosDelAviso(
                titulo="Apple vinculado a tu cuenta",
                title="Apple linked to your account",
                hecho="se ha vinculado un ID de Apple a tu cuenta: con él se puede entrar.",
                done="an Apple ID was linked to your account: it can be used to sign in.",
                # Restablecer la contraseña quita todos los proveedores (#749)
                que_hacer="Restablece tu contraseña: también quitará ese ID de Apple.",
                what_to_do="Reset your password: it will also remove that Apple ID.",
            )
        else:
            textos = _TextosDelAviso(
                titulo="Apple desvinculado de tu cuenta",
                title="Apple unlinked from your account",
                hecho="se ha desvinculado el ID de Apple de tu cuenta.",
                done="the Apple ID was unlinked from your account.",
                que_hacer=_CAMBIALA_YA,
                what_to_do=_CHANGE_IT_NOW,
            )
        return await self._aviso_del_vinculo(to_email, user_name, "Apple", textos)

    async def send_apple_sign_in_stopped_notice(
        self, to_email: str, user_name: str, *, has_password: bool, has_google: bool
    ) -> bool:
        """
        Apple avisó de que su dueño retiró el permiso a la app o borró su Apple ID (ADR-062):
        Apple ya no está en la cuenta y sus sesiones se cerraron. Dice cómo volver a entrar
        (la contraseña, Google o «¿Olvidaste tu contraseña?»). Un aviso de seguridad: nunca
        por Brevo.
        """
        safe_user_name = self._sanitize_name(user_name)
        entrar = f"{_web()}/login"
        restablecer = f"{_web()}/forgot-password"
        titulo = "Has dejado de usar Apple para entrar en Comeback Golf"
        title = "You stopped using Apple to sign in to Comeback Golf"
        hecho = (
            "Apple nos ha avisado de que retiraste el permiso a Comeback Golf o borraste tu "
            "Apple ID, así que hemos quitado Apple de tu cuenta y cerrado tus sesiones. Tu "
            "cuenta y tus resultados siguen ahí."
        )
        done = (
            "Apple told us you revoked Comeback Golf's access or deleted your Apple ID, so we "
            "removed Apple from your account and signed you out. Your account and your "
            "results are still there."
        )
        if has_password:
            volver = "Para volver a entrar, usa tu correo y tu contraseña."
            back = "To sign in again, use your email and your password."
            boton, button, destino = "Entrar", "Sign in", entrar
        elif has_google:
            volver = (
                "Para volver a entrar, usa «Continuar con Google», o crea una contraseña con "
                "«¿Olvidaste tu contraseña?»."
            )
            back = (
                'To sign in again, use "Continue with Google", or create a password with '
                '"Forgot your password?".'
            )
            boton, button, destino = "Entrar", "Sign in", entrar
        else:
            volver = (
                "Para volver a entrar, crea una contraseña con «¿Olvidaste tu contraseña?»: "
                "te mandaremos un enlace a este correo."
            )
            back = (
                'To sign in again, create a password with "Forgot your password?": we will '
                "send a link to this email."
            )
            boton, button, destino = (
                "¿Olvidaste tu contraseña?",
                "Forgot your password?",
                (restablecer),
            )
        subject = f"{titulo} | {title}"
        text_body = f"""
Hola {safe_user_name},

{hecho}

{volver} {destino}

---

Hello {safe_user_name},

{done}

{back} {destino}
        """
        html_body = correo(
            web=_web(),
            resumen=f"{titulo} · {title}",
            etiqueta="Seguridad",
            dibujo=Dibujo.BUNKER,
            titulo=titulo,
            cuerpo=[
                parrafo("Hola ", negrita(safe_user_name), f". {hecho}"),
                aviso(negrita("Cómo volver a entrar. "), volver),
            ],
            boton=Boton(boton, destino),
            ingles=Ingles(frase(negrita(title), f". {done} {back}"), Boton(button, destino)),
            pie="Este aviso se envía cuando Apple nos dice que ya no entras con él. "
            "We send this when Apple tells us you no longer sign in with it.",
        )
        return await self._send_email(to_email, subject, text_body, html_body)

    async def _aviso_del_vinculo(
        self, to_email: str, user_name: str, proveedor: str, textos: "_TextosDelAviso"
    ) -> bool:
        """El correo de un proveedor vinculado o desvinculado, con sus textos (BE #753)."""
        safe_user_name = self._sanitize_name(user_name)
        restablecer = f"{_web()}/forgot-password"
        titulo, title = textos.titulo, textos.title
        hecho, done = textos.hecho, textos.done
        que_hacer, what_to_do = textos.que_hacer, textos.what_to_do
        subject = f"{titulo} - Comeback Golf | {title}"
        text_body = f"""
Hola {safe_user_name},

{titulo}: {hecho}

Si no has sido tú: {que_hacer} {restablecer}

---

Hello {safe_user_name},

{title}: {done}

If it wasn't you: {what_to_do} {restablecer}
        """
        html_body = correo(
            web=_web(),
            resumen=f"{titulo} · {title}",
            etiqueta="Seguridad",
            dibujo=Dibujo.GORRA,
            titulo=titulo,
            cuerpo=[
                parrafo("Hola ", negrita(safe_user_name), f", {hecho}"),
                aviso(negrita("¿No has sido tú? "), que_hacer),
            ],
            boton=Boton("Restablecer la contraseña", restablecer),
            ingles=Ingles(
                frase(negrita(title), f": {done} If it wasn't you: {what_to_do}"),
                Boton("Reset my password", restablecer),
            ),
            pie=f"Este aviso se envía siempre que se vincula o desvincula {proveedor}. "
            f"We always send this when {proveedor} is linked or unlinked.",
        )
        return await self._send_email(to_email, subject, text_body, html_body)

    async def send_register_attempt_notice(self, to_email: str, user_name: str) -> bool:
        """
        El aviso de que alguien intentó registrarse con este correo (fase 3, B2/B3). El
        registro ya no dice que el correo existe: se lo dice a su buzón, como mucho una
        vez al día. Bilingüe (ES/EN), como los demás avisos de seguridad.
        """
        safe_user_name = self._sanitize_name(user_name)
        entrar = f"{_web()}/login"
        restablecer = f"{_web()}/forgot-password"
        subject = (
            "Alguien ha intentado registrarse con tu correo - Comeback Golf | "
            "Someone tried to sign up with your email"
        )
        que_paso = (
            "Alguien ha intentado registrarse con tu correo en Comeback Golf, pero ya "
            "tienes una cuenta con él. No hemos cambiado nada en tu cuenta."
        )
        que_hacer = (
            "Si eras tú, inicia sesión (con tu contraseña o con Google) o, si no la "
            "recuerdas, restablece la contraseña. Si no eras tú, no tienes que hacer nada."
        )
        que_paso_en = (
            "Someone tried to sign up with your email at Comeback Golf, but you already "
            "have an account with it. Nothing has changed in your account."
        )
        que_hacer_en = (
            "If it was you, sign in (with your password or with Google) or, if you don't "
            "remember it, reset your password. If it wasn't you, you don't need to do anything."
        )
        text_body = f"""
Hola {safe_user_name},

{que_paso}

{que_hacer}

Iniciar sesión: {entrar}
Restablecer la contraseña: {restablecer}

Saludos,
El equipo de Comeback Golf

---

Hello {safe_user_name},

{que_paso_en}

{que_hacer_en}

Sign in: {entrar}
Reset your password: {restablecer}

Best regards,
The Comeback Golf Team
        """
        html_body = correo(
            web=_web(),
            resumen="Alguien ha intentado registrarse con tu correo · "
            "Someone tried to sign up with your email",
            etiqueta="Seguridad",
            dibujo=Dibujo.BUNKER,
            titulo="Alguien ha intentado registrarse con tu correo",
            cuerpo=[
                parrafo("Hola ", negrita(safe_user_name), f". {que_paso}"),
                parrafo(que_hacer),
            ],
            boton=Boton("Iniciar sesión", entrar),
            # Corto: va en paralelo con el principal, a media columna
            otros_botones=[Boton("Nueva contraseña", restablecer)],
            ingles=Ingles(
                frase(negrita("Someone tried to sign up with your email."), f" {que_hacer_en}"),
                Boton("Sign in", entrar),
            ),
            pie="Te llega porque alguien intentó registrarse con este correo; como mucho te "
            "enviamos uno al día. You get this because someone tried to sign up with this "
            "email; we send at most one a day.",
        )
        return await self._send_email(
            f'"{safe_user_name}" <{to_email}>', subject, text_body, html_body
        )

    async def send_account_secured_notice(self, to_email: str, user_name: str, via: str) -> bool:
        """
        El aviso de que se ha asegurado una cuenta sin verificar (BE #753). Con un
        proveedor (Google, Apple) se quitó la contraseña; al restablecer («reset»), la que
        vale es la que acaba de elegir.
        """
        safe_user_name = self._sanitize_name(user_name)
        restablecer = f"{_web()}/forgot-password"
        por_un_proveedor = via != "reset"
        if por_un_proveedor:
            que_es = (
                "Como no estaba verificada, quitamos la contraseña y cerramos sus sesiones. "
                'Si quieres contraseña, usa "Olvidé mi contraseña".'
            )
            que_es_en = (
                "As it was not verified, we removed its password and closed its sessions. "
                'To have a password, use "Forgot password".'
            )
        else:
            que_es = (
                "Como no estaba verificada, tu contraseña es ahora la que acabas de elegir "
                "y cerramos las demás sesiones."
            )
            que_es_en = (
                "As it was not verified, your password is now the one you just chose and "
                "we closed the other sessions."
            )
        subject = "Hemos asegurado tu cuenta - Comeback Golf | Your account is secured"
        text_body = f"""
Hola {safe_user_name},

Hemos asegurado tu cuenta de Comeback Golf. {que_es}

---

Hello {safe_user_name},

We have secured your Comeback Golf account. {que_es_en}
        """
        html_body = correo(
            web=_web(),
            resumen="Hemos asegurado tu cuenta · Your account is secured",
            etiqueta="Seguridad",
            dibujo=Dibujo.BUNKER,
            titulo="Hemos asegurado tu cuenta",
            cuerpo=[
                parrafo("Hola ", negrita(safe_user_name), ", hemos asegurado tu cuenta."),
                aviso(que_es),
            ],
            boton=Boton("Olvidé mi contraseña", restablecer)
            if por_un_proveedor
            else Boton("Abrir la aplicación", _web()),
            ingles=Ingles(
                frase(negrita("We have secured your account."), f" {que_es_en}"),
                Boton("Forgot password", restablecer)
                if por_un_proveedor
                else Boton("Open the app", _web()),
            ),
            pie="Este aviso se envía cuando se asegura una cuenta sin verificar. "
            "We send this when an unverified account is secured.",
        )
        return await self._send_email(to_email, subject, text_body, html_body)

    async def send_account_deletion_code(self, to_email: str, user_name: str, code: str) -> bool:
        """
        El código de 6 cifras que confirma el borrado de una cuenta sin contraseña (1 dic
        2026). Vale 15 minutos. El código va en el cuerpo, nunca en el asunto (se ve en la
        lista del buzón y en las notificaciones).
        """
        safe_user_name = self._sanitize_name(user_name)
        perfil = f"{_web()}/profile"
        subject = "Tu código para borrar la cuenta - Comeback Golf | Your account deletion code"
        que_es = "Este es tu código para confirmar que quieres borrar tu cuenta de Comeback Golf."
        que_es_en = (
            "This is your code to confirm that you want to delete your Comeback Golf account."
        )
        no_fuiste = (
            "Si no lo has pedido tú, no lo uses ni se lo des a nadie: tu cuenta sigue igual."
        )
        no_fuiste_en = (
            "If you didn't ask for it, don't use it or share it: your account stays as it is."
        )
        text_body = f"""
Hola {safe_user_name},

{que_es}

Código: {code}

Vale durante 15 minutos.

{no_fuiste}

---

Hello {safe_user_name},

{que_es_en}

Code: {code}

It is valid for 15 minutes.

{no_fuiste_en}
        """
        html_body = correo(
            web=_web(),
            resumen="Tu código para borrar la cuenta · Your account deletion code",
            etiqueta="Tu cuenta",
            dibujo=Dibujo.GORRA,
            titulo="Tu código para borrar la cuenta",
            cuerpo=[
                parrafo("Hola ", negrita(safe_user_name), f". {que_es}"),
                recuadro(code, "Vale durante 15 minutos."),
                aviso(
                    negrita("¿No lo has pedido tú? "),
                    "No lo uses ni se lo des a nadie: tu cuenta sigue igual.",
                ),
            ],
            boton=Boton("Volver a la aplicación", perfil),
            ingles=Ingles(
                frase(negrita(f"Your code: {code}."), f" {que_es_en} It is valid for 15 minutes."),
                Boton("Back to the app", perfil),
            ),
            pie="Este correo se envía solo cuando se pide borrar la cuenta. "
            "We only send this when someone asks to delete the account.",
        )
        return await self._send_email(to_email, subject, text_body, html_body)

    async def send_reauthentication_code(self, to_email: str, user_name: str, code: str) -> bool:
        """
        El código de 6 cifras con el que una cuenta sin contraseña confirma que es suya
        antes de vincular o desvincular Google o Apple (ADR-061). Vale 10 minutos. Como el
        de borrar la cuenta: el código va en el cuerpo, nunca en el asunto, y no sale por
        Brevo (es un secreto).
        """
        safe_user_name = self._sanitize_name(user_name)
        perfil = f"{_web()}/profile"
        subject = "Tu código de confirmación - Comeback Golf | Your confirmation code"
        que_es = (
            "Este es tu código para confirmar que eres tú antes de vincular o desvincular "
            "Google o Apple en tu cuenta de Comeback Golf."
        )
        que_es_en = (
            "This is your code to confirm it is you before linking or unlinking Google or "
            "Apple on your Comeback Golf account."
        )
        no_fuiste = (
            "Si no lo has pedido tú, no lo uses ni se lo des a nadie, y cierra las sesiones "
            "que no reconozcas en tu perfil."
        )
        no_fuiste_en = (
            "If you didn't ask for it, don't use it or share it, and close any sessions you "
            "don't recognise in your profile."
        )
        text_body = f"""
Hola {safe_user_name},

{que_es}

Código: {code}

Vale durante 10 minutos.

{no_fuiste}

---

Hello {safe_user_name},

{que_es_en}

Code: {code}

It is valid for 10 minutes.

{no_fuiste_en}
        """
        html_body = correo(
            web=_web(),
            resumen="Tu código de confirmación · Your confirmation code",
            etiqueta="Tu cuenta",
            # Una gestión pedida por su dueño, como el código de borrar la cuenta
            dibujo=Dibujo.GORRA,
            titulo="Tu código de confirmación",
            cuerpo=[
                parrafo("Hola ", negrita(safe_user_name), f". {que_es}"),
                recuadro(code, "Vale durante 10 minutos."),
                aviso(
                    negrita("¿No lo has pedido tú? "),
                    "No lo uses ni se lo des a nadie, y cierra las sesiones que no "
                    "reconozcas en tu perfil.",
                ),
            ],
            boton=Boton("Volver a la aplicación", perfil),
            ingles=Ingles(
                frase(negrita(f"Your code: {code}."), f" {que_es_en} It is valid for 10 minutes."),
                Boton("Back to the app", perfil),
            ),
            pie="Este correo se envía solo cuando se pide un código de confirmación. "
            "We only send this when someone asks for a confirmation code.",
        )
        return await self._send_email(to_email, subject, text_body, html_body)

    async def send_account_deleted_notice(self, to_email: str, user_name: str) -> bool:
        """
        La confirmación de que el dueño ha eliminado su cuenta (1 dic 2026). Desde el 2 dic
        2026 se anonimiza: los resultados con los demás se quedan como «Jugador eliminado».
        """
        safe_user_name = self._sanitize_name(user_name)
        web = _web()
        subject = "Hemos eliminado tu cuenta - Comeback Golf | Your account has been deleted"
        hecho = (
            "Hemos eliminado tu cuenta de Comeback Golf, como pediste, con tus datos "
            "personales. Esta dirección no volverá a recibir correos nuestros por esa cuenta."
        )
        resultados = (
            "Los resultados de los partidos y torneos que jugaste con otros se conservan para "
            "ellos, a nombre de «Jugador eliminado», sin nada que te identifique."
        )
        hecho_en = (
            "We have deleted your Comeback Golf account, as you asked, with your personal "
            "data. This address will not get any more emails from us about that account."
        )
        resultados_en = (
            "The results of the matches and tournaments you played with others are kept for "
            "them, under «Deleted player», with nothing that identifies you."
        )
        text_body = f"""
Hola {safe_user_name},

{hecho}

{resultados}

Si quieres volver, puedes crear una cuenta nueva cuando quieras: {web}

---

Hello {safe_user_name},

{hecho_en}

{resultados_en}

If you want to come back, you can create a new account at any time: {web}
        """
        html_body = correo(
            web=web,
            resumen="Hemos eliminado tu cuenta · Your account has been deleted",
            etiqueta="Tu cuenta",
            dibujo=Dibujo.GORRA,
            titulo="Hemos eliminado tu cuenta",
            cuerpo=[
                parrafo("Hola ", negrita(safe_user_name), f". {hecho}"),
                parrafo(resultados),
                parrafo("Si quieres volver, puedes crear una cuenta nueva cuando quieras."),
            ],
            boton=Boton("Ir a Comeback Golf", web),
            ingles=Ingles(
                frase(negrita("We have deleted your account."), f" {hecho_en} {resultados_en}"),
                Boton("Go to Comeback Golf", web),
            ),
            pie="Este aviso se envía al eliminar una cuenta. We send this when an account is deleted.",
        )
        return await self._send_email(to_email, subject, text_body, html_body)

    async def send_email_changed_notice(
        self, to_email: str, user_name: str, new_email: str
    ) -> bool:
        """
        El aviso, al correo de ANTES, de que el cambio ya está hecho (BE #753). El nuevo
        va tapado, y dice a quién escribir: con el correo cambiado, el dueño ya no puede
        recuperar la cuenta por su cuenta.
        """
        safe_user_name = self._sanitize_name(user_name)
        nuevo = mask_email(new_email)
        contacto = settings.CONTACT_EMAIL
        subject = "Tu correo ha cambiado - Comeback Golf | Your email has changed"
        text_body = f"""
Hola {safe_user_name},

El correo de tu cuenta de Comeback Golf es ahora {nuevo}.

Si no has sido tú, escríbenos a {contacto}.

---

Hello {safe_user_name},

Your Comeback Golf account email is now {nuevo}.

If it wasn't you, write to us at {contacto}.
        """
        html_body = correo(
            web=_web(),
            resumen="Tu correo ha cambiado · Your email has changed",
            etiqueta="Seguridad",
            dibujo=Dibujo.BUNKER,
            titulo="Tu correo ha cambiado",
            cuerpo=[
                parrafo(
                    "Hola ",
                    negrita(safe_user_name),
                    ", el correo de tu cuenta es ahora ",
                    negrita(nuevo),
                    ".",
                ),
                aviso(
                    negrita("¿No has sido tú? "),
                    "Escríbenos a ",
                    negrita(contacto),
                    " y la recuperamos.",
                ),
            ],
            boton=Boton("Escríbenos", f"mailto:{contacto}"),
            ingles=Ingles(
                frase(
                    negrita("Your account email is now"),
                    f" {nuevo}. If it wasn't you, write to us at {contacto}.",
                ),
                Boton("Write to us", f"mailto:{contacto}"),
            ),
            pie="Este aviso se envía siempre que cambia el correo de una cuenta. "
            "We always send this when an account email changes.",
        )
        return await self._send_email(to_email, subject, text_body, html_body)

    async def send_new_login_notification(
        self, to_email: str, user_name: str, dispositivo: str, cuando: str, pais: str | None
    ) -> bool:
        """
        Aviso de un inicio de sesión desde un dispositivo nuevo (BE #737).

        Bilingüe (ES/EN), con la plantilla común. El botón lleva a la lista de
        dispositivos, donde se puede revocar el que no reconozca.
        """
        safe_user_name = self._sanitize_name(user_name)
        donde = f"{dispositivo} · {pais}" if pais else dispositivo
        subject = (
            "Nuevo inicio de sesión en tu cuenta - Comeback Golf | New sign-in to your account"
        )

        text_body = f"""
Hola {safe_user_name},

Alguien ha entrado en tu cuenta de Comeback Golf desde un dispositivo nuevo:

{donde}
{cuando}

Si has sido tú, no tienes que hacer nada.

Si NO has sido tú, revoca ese dispositivo y cambia tu contraseña:
{_web()}/profile/devices

---

Hello {safe_user_name},

Someone signed in to your Comeback Golf account from a new device: {donde}, {cuando}.
If it wasn't you, revoke it and change your password: {_web()}/profile/devices
        """

        mis_dispositivos = f"{_web()}/profile/devices"
        html_body = correo(
            web=_web(),
            resumen="Nuevo inicio de sesión en tu cuenta · New sign-in to your account",
            etiqueta="Seguridad",
            dibujo=Dibujo.BUNKER,
            titulo="Nuevo inicio de sesión",
            cuerpo=[
                parrafo(
                    "Hola ",
                    negrita(safe_user_name),
                    ", alguien ha entrado en tu cuenta desde un dispositivo nuevo:",
                ),
                parrafo(negrita(donde), " · ", cuando),
                parrafo("Si has sido tú, no tienes que hacer nada."),
                aviso(
                    negrita("¿No has sido tú? "),
                    "Revoca ese dispositivo y cambia tu contraseña ahora.",
                ),
            ],
            boton=Boton("Revisar mis dispositivos", mis_dispositivos),
            ingles=Ingles(
                frase(
                    negrita("New sign-in to your account"),
                    f" from {donde}. If it wasn't you, revoke it and change your password.",
                ),
                Boton("Review my devices", mis_dispositivos),
            ),
            pie="Te avisamos cada vez que se entra desde un dispositivo nuevo. "
            "We let you know whenever a new device signs in.",
        )

        return await self._send_email(to_email, subject, text_body, html_body)

    async def send_session_closed_for_security_notice(
        self, to_email: str, user_name: str, dispositivo: str, cuando: str, pais: str | None
    ) -> bool:
        """
        Aviso de que hemos cerrado la sesión de un dispositivo por seguridad (F-02): su
        refresh token se usó desde dos sitios a la vez.

        Bilingüe (ES/EN), con la plantilla común. El botón lleva a la lista de
        dispositivos.
        """
        safe_user_name = self._sanitize_name(user_name)
        donde = f"{dispositivo} · {pais}" if pais else dispositivo
        mis_dispositivos = f"{_web()}/profile/devices"
        subject = (
            "Hemos cerrado tu sesión en un dispositivo por seguridad - Comeback Golf | "
            "We signed you out of a device for security"
        )
        text_body = f"""
Hola {safe_user_name},

Hemos cerrado tu sesión en un dispositivo por seguridad:

{donde}
{cuando}

Esa sesión se estaba usando desde dos sitios a la vez, algo que puede pasar si alguien
ha copiado tu sesión. En ese dispositivo tendrás que volver a iniciar sesión.

Si no reconoces esta actividad, cambia tu contraseña y revisa tus dispositivos:
{mis_dispositivos}

---

Hello {safe_user_name},

We signed you out of a device for security: {donde}, {cuando}.
That session was being used from two places at once, which can happen if someone copied
your session. You will need to sign in again on that device.
If you don't recognise this, change your password and review your devices: {mis_dispositivos}
        """
        html_body = correo(
            web=_web(),
            resumen="Hemos cerrado tu sesión en un dispositivo · We signed you out of a device",
            etiqueta="Seguridad",
            dibujo=Dibujo.BUNKER,
            titulo="Sesión cerrada por seguridad",
            cuerpo=[
                parrafo(
                    "Hola ",
                    negrita(safe_user_name),
                    ", hemos cerrado tu sesión en un dispositivo por seguridad:",
                ),
                parrafo(negrita(donde), " · ", cuando),
                parrafo(
                    "Esa sesión se estaba usando desde dos sitios a la vez, algo que puede "
                    "pasar si alguien ha copiado tu sesión. En ese dispositivo tendrás que "
                    "volver a iniciar sesión."
                ),
                aviso(
                    negrita("¿No reconoces esta actividad? "),
                    "Revisa tus dispositivos y cambia tu contraseña.",
                ),
            ],
            boton=Boton("Revisar mis dispositivos", mis_dispositivos),
            ingles=Ingles(
                frase(
                    negrita("We signed you out of a device for security"),
                    f": {donde}. That session was being used from two places at once. "
                    "If you don't recognise this, review your devices and change your password.",
                ),
                Boton("Review my devices", mis_dispositivos),
            ),
            pie="Te avisamos siempre que cerramos una sesión por seguridad. "
            "We always let you know when we close a session for security.",
        )
        return await self._send_email(to_email, subject, text_body, html_body)

    async def send_failed_logins_notification(
        self,
        to_email: str,
        user_name: str,
        motivo: str,
        cuando: str,
        pais: str | None,
        fallos: int,
        minutos: int,
    ) -> bool:
        """
        Aviso de intentos fallidos de entrar en la cuenta (BE #732).

        Bilingüe (ES/EN), con la plantilla común. Dice que el dueño puede seguir
        entrando desde sus dispositivos, y el botón lleva a cambiar la contraseña.
        """
        safe_user_name = self._sanitize_name(user_name)
        donde = f"desde {pais}" if pais else "desde otra red"
        from_where = f"from {pais}" if pais else "from another network"
        if minutos >= MINUTOS_POR_HORA:
            horas = minutos // MINUTOS_POR_HORA
            dura, lasts = f"{horas} horas", f"{horas} hours"
        else:
            dura, lasts = f"{minutos} minutos", f"{minutos} minutes"
        if motivo == "aviso":
            que_pasa = (
                f"alguien ha fallado tu contraseña {fallos} veces en la última hora desde "
                "varias redes. Todavía no hemos bloqueado nada: si sigue, pararemos la "
                "entrada desde dispositivos nuevos."
            )
            en = (
                f"{fallos} times in the last hour from several networks. Nothing is blocked "
                "yet; if it goes on, sign-ins from new devices will be paused."
            )
        elif motivo == "dia":
            que_pasa = (
                f"alguien ha fallado tu contraseña {fallos} veces en las últimas 24 horas "
                f"desde varias redes. Hemos bloqueado {dura} la entrada desde dispositivos "
                "nuevos."
            )
            en = (
                f"{fallos} times in the last 24 hours from several networks. Sign-ins from "
                f"new devices are paused for {lasts}."
            )
        elif motivo == "respaldo":
            que_pasa = (
                f"alguien ha fallado tu contraseña {fallos} veces desde muchas redes a la "
                f"vez. Hemos bloqueado {dura} la entrada desde dispositivos nuevos."
            )
            en = (
                f"{fallos} times from many networks. Sign-ins from new devices are paused "
                f"for {lasts}."
            )
        else:
            que_pasa = (
                f"alguien ha fallado tu contraseña {fallos} veces {donde}. Hemos bloqueado "
                f"esos intentos {dura}."
            )
            en = f"{fallos} times {from_where}. Those attempts are blocked for {lasts}."
        subject = (
            "Intentos fallidos de entrar en tu cuenta - Comeback Golf | "
            "Failed sign-in attempts to your account"
        )
        cambiar = f"{_web()}/profile/edit"

        text_body = f"""
Hola {safe_user_name},

{que_pasa[0].upper() + que_pasa[1:]}
{cuando}

Tú puedes seguir entrando con normalidad desde tus dispositivos de siempre.

Si sospechas que alguien conoce tu contraseña, cámbiala:
{cambiar}

---

Hello {safe_user_name},

Someone failed your Comeback Golf password {en}
You can still sign in from your usual devices. If you think someone knows your
password, change it: {cambiar}
        """

        html_body = correo(
            web=_web(),
            resumen="Intentos fallidos de entrar en tu cuenta · Failed sign-in attempts",
            etiqueta="Seguridad",
            dibujo=Dibujo.BUNKER,
            titulo="Intentos fallidos",
            cuerpo=[
                parrafo("Hola ", negrita(safe_user_name), ", ", que_pasa),
                parrafo(cuando),
                parrafo(
                    "Tú puedes seguir entrando con normalidad desde tus dispositivos de siempre."
                ),
                aviso(
                    negrita("¿Crees que alguien conoce tu contraseña? "),
                    "Cámbiala ahora.",
                ),
            ],
            boton=Boton("Cambiar mi contraseña", cambiar),
            ingles=Ingles(
                frase(
                    negrita("Failed sign-in attempts"),
                    f": someone failed your password {en} You can still sign in from your usual devices.",
                ),
                Boton("Change my password", cambiar),
            ),
            pie="Te avisamos como mucho una vez por hora. We let you know at most once an hour.",
        )

        return await self._send_email(to_email, subject, text_body, html_body)

    def _sanitize_name(self, name: str) -> str:
        """Sanitiza un nombre para prevenir inyeccion de headers (RFC 5322)."""
        return (
            name.replace("\n", "")
            .replace("\r", "")
            .replace('"', "")
            # La barra invertida escaparía la comilla de '"nombre" <correo>' (auditoría)
            .replace("\\", "")
            .replace("<", "")
            .replace(">", "")
            .strip()
        )

    async def send_invitation_email(
        self,
        to_email: str,
        invitee_name: str | None,
        inviter_name: str,
        competition_name: str,
        personal_message: str | None,
        expires_at: datetime,
    ) -> bool:
        """
        Envia un email de invitacion a una competicion.

        Bilingüe (ES/EN), con la plantilla común de los correos (BE #389).
        """
        safe_inviter = self._sanitize_name(inviter_name)
        safe_competition = self._sanitize_name(competition_name)
        safe_invitee = self._sanitize_name(invitee_name) if invitee_name else None

        greeting_es = f"Hola {safe_invitee}" if safe_invitee else "Hola"
        greeting_en = f"Hello {safe_invitee}" if safe_invitee else "Hello"

        expires_str = expires_at.strftime("%d/%m/%Y")

        # Mensaje personal (si existe)
        personal_es = ""
        personal_en = ""
        if personal_message:
            personal_es = f'\nMensaje de {safe_inviter}: "{personal_message}"\n'
            personal_en = f'\nMessage from {safe_inviter}: "{personal_message}"\n'

        # El buzón del jugador: «/invitations» no existe y dejaba una página en blanco
        invitations_link = f"{_web_principal()}/player/invitations"
        register_link = f"{_web_principal()}/register"

        subject = (
            f"Te han invitado a {safe_competition} | You've been invited to {safe_competition}"
        )

        # Texto para no registrados
        unregistered_es = ""
        unregistered_en = ""
        if not safe_invitee:
            unregistered_es = f"\nAun no tienes cuenta? Registrate aqui: {register_link}\n"
            unregistered_en = f"\nDon't have an account yet? Register here: {register_link}\n"

        text_body = f"""
{greeting_es},

{safe_inviter} te ha invitado a participar en la competicion "{safe_competition}" en Comeback Golf.
{personal_es}
La invitacion expira el {expires_str}.

Para responder a la invitacion, visita: {invitations_link}
{unregistered_es}
Saludos,
El equipo de Comeback Golf

---

{greeting_en},

{safe_inviter} has invited you to join the competition "{safe_competition}" on Comeback Golf.
{personal_en}
The invitation expires on {expires_str}.

To respond to the invitation, visit: {invitations_link}
{unregistered_en}
Best regards,
The Comeback Golf Team
        """

        # El título ya dice quién invita: la frase solo presenta la competición
        presenta: tuple[str, ...] = ("Esta es la competición a la que ",)
        if safe_invitee:
            presenta = ("Hola ", negrita(safe_invitee), ", esta es la competición a la que ")
        cuerpo = [
            parrafo(*presenta, "te invita:"),
            recuadro(safe_competition, f"Responde antes del {expires_str}"),
        ]
        if personal_message:
            cuerpo.append(cita(personal_message, safe_inviter))
        otros_botones = []
        if not safe_invitee:
            cuerpo.append(
                parrafo(
                    "¿Aún no tienes cuenta? Créala con este mismo correo y la invitación "
                    "te estará esperando.",
                    pequeno=True,
                )
            )
            otros_botones.append(Boton("Crear mi cuenta", register_link))
        html_body = correo(
            web=_web_principal(),
            resumen=f"{safe_inviter} te invita a {safe_competition} · "
            f"{safe_inviter} invites you to {safe_competition}",
            etiqueta="Invitación",
            dibujo=Dibujo.CARRITO,
            titulo=f"{safe_inviter} te invita a jugar",
            cuerpo=cuerpo,
            boton=Boton("Ver la invitación", invitations_link),
            otros_botones=otros_botones,
            ingles=Ingles(
                frase(
                    negrita(f"{safe_inviter} invites you to play {safe_competition}"),
                    f". Reply before {expires_str}.",
                ),
                Boton("View invitation", invitations_link),
            ),
            pie="Te llega porque alguien te invitó en Comeback Golf. "
            "You get this because someone invited you on Comeback Golf.",
        )

        recipient = f'"{safe_invitee}" <{to_email}>' if safe_invitee else to_email
        return await self._send_email(
            recipient, subject, text_body, html_body, puede_ir_por_brevo=True
        )

    async def send_handicaps_pending_email(
        self,
        to_email: str,
        organizer_name: str,
        competition_name: str,
        competition_id: str,
        pending_names: list[str],
    ) -> bool:
        """
        Avisa al organizador de que hay hándicaps sin actualizar con la RFEG (#251).

        Bilingüe (ES/EN), con la plantilla común de los correos (BE #389).
        """
        safe_organizer = self._sanitize_name(organizer_name)
        safe_competition = self._sanitize_name(competition_name)
        nombres = [self._sanitize_name(n) for n in pending_names if n]
        lista = ", ".join(nombres)
        enlace = f"{_web_principal()}/competitions/{competition_id}"

        subject = (
            f"Hándicaps sin actualizar en {safe_competition} | "
            f"Handicaps not updated in {safe_competition}"
        )
        # El texto aprobado por Agustín el 16 nov 2026: en la lista hay también no
        # encontrados y extranjeros, y para ellos reintentar no sirve
        a_mano = (
            "A los que no se encontraron, o no tienen licencia española, ponles el "
            "hándicap a mano desde la ficha de la competición. Si la RFEG no respondió, "
            "vuelve a intentarlo con «Actualizar hándicaps»."
        )
        by_hand = (
            "For those who weren't found, or don't have a Spanish licence, set their "
            "handicap by hand from the competition page. If the RFEG didn't respond, try "
            'again with "Update handicaps".'
        )
        text_body = f"""
Hola {safe_organizer},

Estos jugadores no se han podido actualizar con la RFEG en {safe_competition}: {lista}. {a_mano}

{enlace}

Saludos,
El equipo de Comeback Golf

---

Hello {safe_organizer},

These players could not be updated with the RFEG in {safe_competition}: {lista}. {by_hand}

{enlace}

Best regards,
The Comeback Golf Team
        """

        html_body = correo(
            web=_web_principal(),
            resumen=f"Hándicaps sin actualizar en {safe_competition} · "
            f"Handicaps not updated in {safe_competition}",
            etiqueta="Hándicaps",
            dibujo=Dibujo.TARJETA,
            titulo="Hay hándicaps sin actualizar",
            cuerpo=[
                parrafo(
                    "Hola ",
                    negrita(safe_organizer),
                    ", estos jugadores no se han podido actualizar con la RFEG en ",
                    negrita(safe_competition),
                    ":",
                ),
                recuadro(safe_competition, *nombres),
                parrafo(a_mano),
            ],
            boton=Boton("Ver la competición", enlace),
            ingles=Ingles(
                frase(
                    negrita(
                        f"These players could not be updated with the RFEG in {safe_competition}"
                    ),
                    f": {lista}. {by_hand}",
                ),
                Boton("View competition", enlace),
            ),
            pie="Te llega porque organizas esta competición en Comeback Golf. "
            "You get this because you organise this competition on Comeback Golf.",
        )

        recipient = f'"{safe_organizer}" <{to_email}>'
        return await self._send_email(
            recipient, subject, text_body, html_body, puede_ir_por_brevo=True
        )

    async def send_handicap_not_found_email(
        self,
        to_email: str,
        player_name: str,
        competition_name: str,
    ) -> bool:
        """
        Avisa al jugador español al que la RFEG no encontró (H3, 15 nov 2026).

        Con el texto aprobado por Agustín el 15 nov 2026. Bilingüe (ES/EN), con la
        plantilla común de los correos (BE #389). El botón abre la edición de su
        perfil, que es donde se corrige el nombre y se vuelve a pedir a la RFEG.
        """
        safe_player = self._sanitize_name(player_name)
        safe_competition = self._sanitize_name(competition_name)
        enlace = f"{_web_principal()}/profile/edit"
        revisa = (
            "Revisa que tu nombre y apellidos en tu perfil sean los de tu licencia, "
            "y vuelve a pedirlo desde tu perfil."
        )
        check = (
            "Check that the first and last names in your profile match your licence, "
            "and request it again from your profile."
        )

        subject = (
            f"No hemos encontrado tu hándicap en la RFEG para {safe_competition} | "
            f"We could not find your RFEG handicap for {safe_competition}"
        )
        text_body = f"""
Hola {safe_player},

No hemos encontrado tu hándicap en la RFEG para {safe_competition}. {revisa}

{enlace}

Saludos,
El equipo de Comeback Golf

---

Hello {safe_player},

We could not find your handicap in the RFEG for {safe_competition}. {check}

{enlace}

Best regards,
The Comeback Golf Team
        """

        html_body = correo(
            web=_web_principal(),
            resumen=f"No hemos encontrado tu hándicap en la RFEG para {safe_competition} · "
            f"We could not find your RFEG handicap for {safe_competition}",
            etiqueta="Hándicap",
            dibujo=Dibujo.TARJETA,
            titulo="No hemos encontrado tu hándicap",
            cuerpo=[
                parrafo(
                    "Hola ",
                    negrita(safe_player),
                    ", no hemos encontrado tu hándicap en la RFEG para ",
                    negrita(safe_competition),
                    ".",
                ),
                parrafo(revisa),
            ],
            boton=Boton("Ir a mi perfil", enlace),
            ingles=Ingles(
                frase(
                    negrita(f"We could not find your handicap in the RFEG for {safe_competition}"),
                    f". {check}",
                ),
                Boton("Go to my profile", enlace),
            ),
            pie="Te llega porque juegas esta competición en Comeback Golf. "
            "You get this because you play this competition on Comeback Golf.",
        )

        recipient = f'"{safe_player}" <{to_email}>'
        return await self._send_email(
            recipient, subject, text_body, html_body, puede_ir_por_brevo=True
        )

    async def send_scheduled_handicaps_update_skipped_email(
        self,
        to_email: str,
        organizer_name: str,
        competition_name: str,
        competition_id: str,
        reason: str,
    ) -> bool:
        """
        Avisa al organizador de que su actualización programada no se lanzó (#251).

        Bilingüe (ES/EN), con la plantilla común de los correos (BE #389).
        """
        safe_organizer = self._sanitize_name(organizer_name)
        safe_competition = self._sanitize_name(competition_name)
        enlace = f"{_web_principal()}/competitions/{competition_id}"

        subject = (
            f"No se actualizaron los hándicaps de {safe_competition} | "
            f"Handicaps of {safe_competition} were not updated"
        )
        text_body = f"""
Hola {safe_organizer},

La actualización de hándicaps que programaste en "{safe_competition}" no se lanzó: {reason}

Puedes programarla de nuevo o usar el botón «Actualizar hándicaps» de la competición cuando se pueda: {enlace}

Saludos,
El equipo de Comeback Golf

---

Hello {safe_organizer},

The handicap update you scheduled for "{safe_competition}" did not run. The reason is in the Spanish part above.

You can schedule it again or use the "Update handicaps" button on the competition: {enlace}

Best regards,
The Comeback Golf Team
        """

        html_body = correo(
            web=_web_principal(),
            resumen=f"No se actualizaron los hándicaps de {safe_competition} · "
            f"Handicaps of {safe_competition} were not updated",
            etiqueta="Hándicaps",
            dibujo=Dibujo.TARJETA,
            titulo="Tu actualización programada no se lanzó",
            cuerpo=[
                parrafo(
                    "Hola ",
                    negrita(safe_organizer),
                    ", la actualización de hándicaps que programaste no se lanzó:",
                ),
                recuadro(safe_competition, reason),
                parrafo(
                    "Puedes programarla de nuevo o usar el botón «Actualizar hándicaps» "
                    "de la competición cuando se pueda."
                ),
            ],
            boton=Boton("Ver la competición", enlace),
            ingles=Ingles(
                frase(
                    negrita(f"The scheduled handicap update for {safe_competition} did not run"),
                    ". The reason is in the Spanish part above.",
                ),
                Boton("View competition", enlace),
            ),
            pie="Te llega porque organizas esta competición en Comeback Golf. "
            "You get this because you organise this competition on Comeback Golf.",
        )

        recipient = f'"{safe_organizer}" <{to_email}>'
        return await self._send_email(
            recipient, subject, text_body, html_body, puede_ir_por_brevo=True
        )

    async def send_friend_request_email(
        self,
        to_email: str,
        addressee_name: str,
        requester_name: str,
    ) -> bool:
        """
        Envia un email notificando una nueva solicitud de amistad.

        Bilingüe (ES/EN), con la plantilla común de los correos (BE #389).
        """
        safe_addressee = self._sanitize_name(addressee_name)
        safe_requester = self._sanitize_name(requester_name)

        friends_link = f"{_web_principal()}/friends"

        subject = f"{safe_requester} quiere ser tu amigo | {safe_requester} wants to be your friend"

        text_body = f"""
Hola {safe_addressee},

{safe_requester} te ha enviado una solicitud de amistad en Comeback Golf.

Para aceptarla o rechazarla, visita: {friends_link}

Saludos,
El equipo de Comeback Golf

---

Hello {safe_addressee},

{safe_requester} has sent you a friend request on Comeback Golf.

To accept or decline it, visit: {friends_link}

Best regards,
The Comeback Golf Team
        """

        html_body = correo(
            web=_web_principal(),
            resumen=f"{safe_requester} quiere ser tu amigo · "
            f"{safe_requester} wants to be your friend",
            etiqueta="Amigos",
            dibujo=Dibujo.PALOS,
            titulo=f"{safe_requester} quiere ser tu amigo",
            cuerpo=[
                parrafo(
                    "Hola ",
                    negrita(safe_addressee),
                    ", ",
                    negrita(safe_requester),
                    " te ha enviado una solicitud de amistad en Comeback Golf. "
                    "Acéptala o recházala desde tu lista de amigos.",
                ),
            ],
            boton=Boton("Ver la solicitud", friends_link),
            ingles=Ingles(
                frase(
                    negrita(f"{safe_requester} sent you a friend request."),
                    " Accept or decline it from your friends list.",
                ),
                Boton("View request", friends_link),
            ),
            pie="Te llega porque alguien quiere añadirte como amigo en Comeback Golf. "
            "You get this because someone wants to add you as a friend on Comeback Golf.",
        )

        recipient = f'"{safe_addressee}" <{to_email}>'
        return await self._send_email(
            recipient, subject, text_body, html_body, puede_ir_por_brevo=True
        )
