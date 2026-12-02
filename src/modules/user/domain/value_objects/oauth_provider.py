"""
OAuth Provider Value Object - Domain Layer

Enum que representa los proveedores OAuth soportados.
"""

from enum import StrEnum


class OAuthProvider(StrEnum):
    """
    Proveedores OAuth soportados por el sistema.

    Cada miembro necesita su evento de auditoría (security_audit_logger) y su aviso por
    correo al vincularlo (cierra_lo_que_no_se_probo): los tests lo comprueban.
    """

    GOOGLE = "google"
    APPLE = "apple"
