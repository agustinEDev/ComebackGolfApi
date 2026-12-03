"""
La configuración de los avisos al móvil (ADR-063): si están encendidos y por dónde.

Encendidos con APNs (iOS: `APNS_KEY_ID`, `APNS_PRIVATE_KEY` y `APPLE_TEAM_ID`, que firma
el JWT del proveedor) o con FCM (Android: `FCM_SERVICE_ACCOUNT_JSON`). Sin ninguno, las
rutas de los tokens responden 404, como si no existieran. Con uno solo, solo se aceptan
los tokens de su plataforma. Las claves son secretos: el `repr` no las enseña.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from src.modules.user.domain.value_objects.push_token import PushPlatform


@dataclass(frozen=True)
class ConfiguracionDePush:
    """Las variables de los avisos, ya leídas."""

    apns_key_id: str = ""
    apns_private_key: str = field(default="", repr=False)
    apple_team_id: str = ""
    fcm_service_account_json: str = field(default="", repr=False)

    @classmethod
    def desde(cls, entorno: Mapping[str, str]) -> "ConfiguracionDePush":
        """Desde el entorno (o cualquier diccionario, en los tests)."""
        return cls(
            apns_key_id=(entorno.get("APNS_KEY_ID") or "").strip(),
            apns_private_key=(entorno.get("APNS_PRIVATE_KEY") or "").strip(),
            apple_team_id=(entorno.get("APPLE_TEAM_ID") or "").strip(),
            fcm_service_account_json=(entorno.get("FCM_SERVICE_ACCOUNT_JSON") or "").strip(),
        )

    @property
    def apns(self) -> bool:
        """Si se puede avisar a iOS: con la clave de APNs, su id y el Team ID."""
        return bool(self.apns_key_id and self.apns_private_key and self.apple_team_id)

    @property
    def fcm(self) -> bool:
        """Si se puede avisar a Android: con la cuenta de servicio de Firebase."""
        return bool(self.fcm_service_account_json)

    @property
    def activado(self) -> bool:
        """Si los avisos están encendidos: con APNs o con FCM."""
        return self.apns or self.fcm

    @property
    def plataformas(self) -> frozenset[PushPlatform]:
        """Las plataformas cuyos tokens se aceptan: las que tienen su proveedor."""
        return frozenset(
            plataforma
            for plataforma, puede in (
                (PushPlatform.IOS, self.apns),
                (PushPlatform.ANDROID, self.fcm),
            )
            if puede
        )
