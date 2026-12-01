"""
Contact Mailer - Infrastructure Layer

Manda los mensajes del formulario de contacto al buzón de la app, en texto plano y con
«Responder a» quien escribe (6 nov 2026). Desde el 7 nov, por la pieza común de envío
(Mailgun, con Resend y Brevo de respaldo, o Mailpit en el Kind).
"""

from src.config.settings import settings
from src.modules.support.application.ports.contact_mailer import IContactMailer
from src.shared.infrastructure.email.envio_de_correo import (
    CorreoSaliente,
    EnvioConRespaldo,
    envio_de_la_app,
)


class ContactMailer(IContactMailer):
    """El mensaje de contacto, al buzón de CONTACT_EMAIL."""

    def __init__(self, envio: EnvioConRespaldo | None = None, to_email: str | None = None):
        """Con el envío y el buzón de la configuración, salvo los que se pasen (tests)."""
        self._envio = envio or envio_de_la_app()
        self._to_email = to_email

    async def send(self, subject: str, text: str, reply_to: str | None) -> bool:
        """Lo manda; False si no salió (sin clave, cupo, red...)."""
        # Una dirección con tildes no se puede poner en una cabecera: sin «Responder a»
        # (la dirección ya va en el cuerpo)
        return await self._envio.send(
            CorreoSaliente(
                to=self._to_email or settings.CONTACT_EMAIL,
                subject=subject,
                text=text,
                reply_to=reply_to if reply_to and reply_to.isascii() else None,
                # Ni token ni seguridad: puede salir por Brevo si Mailgun y Resend no pueden
                puede_ir_por_brevo=True,
            )
        )
