"""Los errores de compartir (ADR-068), cada uno con su `error_code` de la API."""

from enum import StrEnum


class ShareError(Exception):
    """Base de los errores de compartir; cada uno lleva su `error_code`."""

    error_code: str


class ShareTargetNotFoundError(ShareError):
    """No existe, o quien comparte no lo ve: el mismo error para los dos."""

    error_code = "SHARE_TARGET_NOT_FOUND"


class MotivoNoDisponible(StrEnum):
    """Por qué aún no se puede compartir."""

    NOT_STARTED = "NOT_STARTED"
    # Un partido terminado sin resultado que enseñar: nunca un «AS» inventado
    NO_RESULT = "NO_RESULT"
    # Una partida rápida aún sin terminar (su clasificación sale al acabar)
    NOT_FINISHED = "NOT_FINISHED"
    # Una tarjeta sin ningún hoyo, unas estadísticas sin ninguna vuelta
    NO_SCORES = "NO_SCORES"


class ShareNotAvailableError(ShareError):
    """Existe y lo ve, pero aún no hay nada que compartir."""

    error_code = "SHARE_NOT_AVAILABLE"

    def __init__(self, reason: MotivoNoDisponible):
        super().__init__(f"Not available: {reason.value}")
        self.reason = reason


class ShareLimitReachedError(ShareError):
    """Ya creó los que caben en 24 h."""

    error_code = "SHARE_LIMIT_REACHED"


class ShareNotFoundError(ShareError):
    """La referencia no es de ningún compartido (o tiene mala forma)."""

    error_code = "SHARE_NOT_FOUND"


class ShareNotSupportedError(ShareError):
    """Ese tipo no va con ese alcance, o le falta (o sobra) el destino o el jugador."""

    error_code = "SHARE_NOT_SUPPORTED"


class ShareTooBigError(ShareError):
    """La instantánea no cabe (no pasa con los cortes de los nombres: es la última red)."""

    error_code = "SHARE_TOO_BIG"


class PintorOcupadoError(ShareError):
    """No se pudo pintar la imagen: no hubo hueco a tiempo, o falló al pintar."""

    error_code = "SHARE_IMAGE_UNAVAILABLE"
