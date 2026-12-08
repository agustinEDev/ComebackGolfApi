"""
La tabla `push_tokens` (ADR-063): el token de avisos de cada dispositivo.

Una fila por dispositivo como mucho (la clave primaria es el dispositivo), y un token en
una sola fila (único). Cuelga de `user_devices` con borrado en cascada: borrar el
dispositivo —la cuenta, la purga de los que no se usan— se lleva su token. No hay
entidad mapeada: el repositorio lee y escribe la tabla y devuelve el Value Object.
"""

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, String, Table

from src.modules.user.domain.value_objects.push_token import MAX_LONGITUD_DEL_TOKEN
from src.modules.user.domain.value_objects.user_device_id import UserDeviceId
from src.shared.infrastructure.persistence.sqlalchemy.base import metadata
from src.shared.infrastructure.persistence.sqlalchemy.tipos_de_id import tipo_de_id

UserDeviceIdDecorator = tipo_de_id(UserDeviceId)

push_tokens_table = Table(
    "push_tokens",
    metadata,
    Column(
        "device_id",
        UserDeviceIdDecorator,
        ForeignKey("user_devices.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("platform", String(10), nullable=False),
    # Único: el mismo teléfono con otra cuenta se lo lleva (caso 3 de la tabla)
    Column("token", String(MAX_LONGITUD_DEL_TOKEN), nullable=False, unique=True),
    # Solo iOS: production o sandbox
    Column("apns_environment", String(10), nullable=True),
    # El último número del icono que llegó a este dispositivo (migración e7b1c3d5f9a2):
    # el silencioso no se repite si no cambia. NULL al guardar un token: lo recibe
    Column("last_badge", Integer, nullable=True),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
    # Las de la migración c4f8a2d6e1b9, también aquí: los tests ven lo mismo que producción
    CheckConstraint("platform IN ('IOS', 'ANDROID')", name="ck_push_tokens_platform"),
    CheckConstraint(
        "(platform = 'IOS' AND apns_environment IS NOT NULL"
        " AND apns_environment IN ('production', 'sandbox'))"
        " OR (platform = 'ANDROID' AND apns_environment IS NULL)",
        name="ck_push_tokens_apns_environment",
    ),
)
