"""
El envío por la plataforma de cada dispositivo (ADR-063): iOS por APNs, Android por FCM.
Sin el proveedor de una plataforma, sus dispositivos no se aceptan (y sus avisos se
descartan en el envío).
"""

from src.modules.user.application.ports.push_sender_port import (
    Entrega,
    MensajePush,
    ResultadoDelEnvio,
)
from src.modules.user.domain.value_objects.push_token import PushPlatform, PushToken
from src.modules.user.infrastructure.external.apns_push_sender import ApnsPushSender
from src.modules.user.infrastructure.external.fcm_push_sender import FcmPushSender


class PushSenderPorPlataforma:
    """Cumple `IPushSender` con los proveedores configurados."""

    def __init__(self, apns: ApnsPushSender | None, fcm: FcmPushSender | None):
        self._apns = apns
        self._fcm = fcm

    def _de(self, plataforma: PushPlatform) -> ApnsPushSender | FcmPushSender | None:
        return self._apns if plataforma is PushPlatform.IOS else self._fcm

    def acepta(self, plataforma: PushPlatform) -> bool:
        return self._de(plataforma) is not None

    async def envia(self, token: PushToken, mensaje: MensajePush) -> Entrega:
        proveedor = self._de(token.platform)
        if proveedor is None:
            return Entrega(ResultadoDelEnvio.FAILED)
        return await proveedor.envia(token, mensaje)

    async def cierra(self) -> None:
        """Cierra las conexiones (al apagar la app)."""
        for proveedor in (self._apns, self._fcm):
            if proveedor is not None:
                await proveedor.cierra()
