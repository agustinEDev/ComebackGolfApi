"""
La barra (color y género) tal como llega a la API, en un solo sitio: la usan las partidas
rápidas, las inscripciones y los enlaces de invitación (ADR-067).
"""

from src.modules.golf_course.domain.value_objects.tee_color import TeeColor

# Del enum, no de una lista escrita a mano: añadir un color nuevo no puede dejar la
# validación de la API por detrás del dominio.
TEE_COLOR_PATTERN = f"^({'|'.join(TeeColor)})$"
TEE_GENDER_PATTERN = "^(MALE|FEMALE)$"


def require_tee_pair(tee_color: str | None, tee_gender: str | None) -> None:
    """
    El color y el género van juntos: son las dos mitades de la misma identidad.

    Ni un color suelto ni un género suelto señalan una salida concreta, así que se rechaza
    cualquiera de las dos mitades por separado antes de preguntar al campo si existe.
    """
    if (tee_color is None) != (tee_gender is None):
        raise ValueError("tee_color and tee_gender must be provided together.")
