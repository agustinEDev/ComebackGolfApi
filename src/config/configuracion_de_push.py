"""
La configuración de los avisos al móvil (ADR-063): si están encendidos y por dónde.

Encendidos con APNs (iOS: `APNS_KEY_ID` y `APNS_PRIVATE_KEY`) o con FCM (Android:
`FCM_SERVICE_ACCOUNT_JSON`). Sin ninguno, las rutas de los tokens responden 404, como
si no existieran, y no se guarda nada. Las claves son secretos: el `repr` no las enseña.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ConfiguracionDePush:
    """Las variables de los avisos, ya leídas."""

    apns_key_id: str = ""
    apns_private_key: str = field(default="", repr=False)
    fcm_service_account_json: str = field(default="", repr=False)

    @classmethod
    def desde(cls, entorno: Mapping[str, str]) -> "ConfiguracionDePush":
        """Desde el entorno (o cualquier diccionario, en los tests)."""
        return cls(
            apns_key_id=(entorno.get("APNS_KEY_ID") or "").strip(),
            apns_private_key=(entorno.get("APNS_PRIVATE_KEY") or "").strip(),
            fcm_service_account_json=(entorno.get("FCM_SERVICE_ACCOUNT_JSON") or "").strip(),
        )

    @property
    def apns(self) -> bool:
        """Si se puede avisar a iOS: con la clave de APNs y su id."""
        return bool(self.apns_key_id and self.apns_private_key)

    @property
    def fcm(self) -> bool:
        """Si se puede avisar a Android: con la cuenta de servicio de Firebase."""
        return bool(self.fcm_service_account_json)

    @property
    def activado(self) -> bool:
        """Si los avisos están encendidos: con APNs o con FCM."""
        return self.apns or self.fcm
