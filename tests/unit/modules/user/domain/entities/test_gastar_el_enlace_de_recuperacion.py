"""
Gastar el enlace de restablecer (ADR-057): al tercer rechazo por «ya usada», o si la
contraseña cambió mientras se comprobaba.

| Caso | Situación                         | Resultado                               |
|------|-----------------------------------|-----------------------------------------|
| G1   | el enlace vigente                 | True; ya no vale y se apunta el cambio  |
| G2   | otro enlace (uno anterior)        | False; el vigente sigue valiendo        |
| G3   | sin ningún enlace pedido          | False; nada cambia                      |
"""

from unittest.mock import MagicMock

from src.config.dependencies.usuarios import get_reset_password_use_case
from src.config.rechazos_del_enlace_de_recuperacion import rechazos_del_enlace_de_recuperacion
from src.modules.user.domain.entities.user import User


def _usuaria() -> User:
    user = User.create(
        first_name="Ana",
        last_name="Prueba",
        email_str="ana.enlace@example.com",
        plain_password="Pr1mera!Clave-Larga",
    )
    user.confirm_email_ownership()
    return user


def test_g1_el_enlace_vigente_se_gasta():
    user = _usuaria()
    token = user.generate_password_reset_token()
    antes = user.updated_at

    assert user.gasta_el_enlace_de_recuperacion(token) is True
    assert user.password_reset_token is None
    assert user.reset_token_expires_at is None
    assert user.updated_at >= antes  # la fila cambió (/code-review)


def test_g2_otro_enlace_no_gasta_el_vigente():
    user = _usuaria()
    viejo = user.generate_password_reset_token()
    vigente = user.generate_password_reset_token()

    assert user.gasta_el_enlace_de_recuperacion(viejo) is False
    assert user.can_reset_password(vigente)


def test_g3_sin_enlace_no_cambia_nada():
    user = _usuaria()

    assert user.gasta_el_enlace_de_recuperacion("cualquiera") is False
    assert user.password_reset_token is None


def test_la_app_le_pasa_el_tope_de_rechazos_a_la_recuperacion():
    caso = get_reset_password_use_case(
        uow=MagicMock(), email_service=MagicMock(), security_audit=MagicMock()
    )

    assert caso._rechazos is rechazos_del_enlace_de_recuperacion
