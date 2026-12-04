"""El dispositivo de la sesión, por su id (ADR-063): el de los tokens de avisos."""

from src.modules.user.application.exceptions import PushDeviceNotFoundError
from src.modules.user.domain.value_objects.user_device_id import UserDeviceId


def dispositivo_legible(device_id: str) -> UserDeviceId:
    """El id del dispositivo, o PushDeviceNotFoundError si no se puede leer."""
    try:
        return UserDeviceId.from_string(device_id)
    except (ValueError, TypeError):
        raise PushDeviceNotFoundError("Dispositivo desconocido.") from None
