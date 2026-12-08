"""
Con los avisos apagados no se encola nada (ADR-063, decisión del dueño del 4 dic 2026):
sin APNs ni FCM, el buzón de cada petición y el de Actividad no escriben en la cola.
"""

from unittest.mock import MagicMock

from src.config.configuracion_de_push import ConfiguracionDePush
from src.config.dependencies.comun import buzon_sobre, get_activity_units_of_work
from src.config.settings import Settings
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS
from src.modules.user.infrastructure.persistence.sqlalchemy.push_outbox_repository import (
    SQLAlchemyPushOutboxRepository,
)


def test_buzon_sobre_with_push_off_is_the_one_that_queues_nothing(monkeypatch):
    """Given ningún proveedor / When se pide el buzón / Then el que no encola (también el de Actividad)."""
    monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush())

    assert buzon_sobre(MagicMock()) is SIN_AVISOS
    assert get_activity_units_of_work(MagicMock()).buzon is SIN_AVISOS


def test_buzon_sobre_with_a_provider_is_the_outbox(monkeypatch):
    """Given APNs configurado / When se pide el buzón / Then la cola, sobre esa sesión."""
    monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush(apns=True))

    assert isinstance(buzon_sobre(MagicMock()), SQLAlchemyPushOutboxRepository)
