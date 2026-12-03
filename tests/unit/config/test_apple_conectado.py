"""
Las piezas de Apple en la composition root (ADR-060): con Apple apagado no hay servicio
ni sello, y un caso de uso de Apple no se puede construir; la revocación al momento llega
a los dos borrados de cuenta y a desvincular.
"""

from unittest.mock import MagicMock

import pytest

from src.config import dependencies
from src.config.dependencies import comun
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)


def test_apple_service_and_sealer_with_apple_disabled_are_none(monkeypatch):
    """
    Given: Apple apagado
    When: Se piden el servicio de Apple y el sello
    Then: None los dos (nada sale a la red)
    """
    monkeypatch.setattr(type(comun.settings), "apple_habilitado", property(lambda s: False))

    assert dependencies.get_apple_sign_in_service() is None
    assert dependencies.get_sello_de_vuelta(cifrado=None) is None


def test_apple_service_is_one_per_process(monkeypatch):
    """
    Given: Apple encendido
    When: Se pide el servicio dos veces
    Then: Es el mismo (guarda las claves públicas y el client secret)
    """
    monkeypatch.setattr(type(comun.settings), "apple_habilitado", property(lambda s: True))
    monkeypatch.setattr(comun, "_servicio_de_apple", {})
    monkeypatch.setattr(comun.ConfiguracionDeApple, "desde_settings", lambda _s: "config")
    monkeypatch.setattr(
        comun, "AppleSignInService", lambda config, claves: MagicMock(config=config, claves=claves)
    )

    primero = dependencies.get_apple_sign_in_service()

    assert primero is dependencies.get_apple_sign_in_service()
    assert primero.config == "config"
    # Con el cliente del JWKS del proceso, el mismo que leen los avisos (ADR-062)
    assert primero.claves is comun.get_claves_de_apple()


@pytest.mark.parametrize(
    "faltan", [("apple",), ("sello",), ("cifrado",), ("apple", "sello", "cifrado")]
)
def test_apple_use_cases_cannot_be_built_without_apple(faltan):
    """
    Given: Alguna pieza de Apple a None (Apple apagado)
    When: Se construyen los casos de uso de entrar y vincular
    Then: RuntimeError: sus rutas ya dieron 404 antes de pedirlos
    """
    piezas = {n: (None if n in faltan else MagicMock()) for n in ("apple", "sello", "cifrado")}

    with pytest.raises(RuntimeError):
        dependencies.get_apple_login_use_case(
            uow=MagicMock(),
            token_service=MagicMock(),
            register_device_use_case=MagicMock(),
            aviso=MagicMock(),
            security_audit=MagicMock(),
            email_service=MagicMock(),
            **piezas,
        )
    with pytest.raises(RuntimeError):
        dependencies.get_link_apple_account_use_case(
            uow=MagicMock(), security_audit=MagicMock(), email_service=MagicMock(), **piezas
        )


@pytest.mark.parametrize(
    "proveedor",
    ["get_delete_own_account_use_case", "get_admin_delete_user_use_case"],
)
def test_account_deletion_gets_the_immediate_revocation(proveedor):
    """
    Given: El proveedor de un borrado de cuenta
    When: Se construye con la revocación al momento
    Then: El caso de uso la tiene (revoca tras confirmar el borrado)
    """
    revocaciones = IntentaLasRevocaciones(MagicMock(), None, None)
    otros = {
        "get_delete_own_account_use_case": {"email_service": MagicMock(), "buzon": MagicMock()},
        "get_admin_delete_user_use_case": {},
    }[proveedor]

    caso = getattr(dependencies, proveedor)(
        user_uow=MagicMock(),
        anonimiza=MagicMock(),
        security_audit=MagicMock(),
        quick_match_purge=MagicMock(),
        revocaciones=revocaciones,
        **otros,
    )

    # El borrado propio la tiene en lo que remata el borrado (común con Apple, ADR-062)
    assert getattr(caso, "_remata", caso)._revocaciones is revocaciones


@pytest.mark.asyncio
async def test_revocations_use_their_own_session_not_the_request_one():
    """
    Given: La sesión de la petición
    When: Se piden la sesión de las revocaciones y su servicio
    Then: Es otra sesión, del mismo motor, y la unidad de trabajo del servicio va sobre ella
    """
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    motor = create_async_engine("postgresql+asyncpg://u:p@localhost/db")
    peticion = AsyncSession(bind=motor)
    generador = dependencies.get_sesion_de_las_revocaciones(peticion)
    propia = await anext(generador)
    try:
        assert propia is not peticion
        assert propia.bind is peticion.bind
        servicio = dependencies.get_intenta_las_revocaciones(
            sesion=propia, apple=None, cifrado=None
        )
        assert servicio._uow._session is propia
    finally:
        await generador.aclose()
        await peticion.close()
        await motor.dispose()
