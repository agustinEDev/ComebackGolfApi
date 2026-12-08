"""
Gastar el enlace de restablecer (ADR-057): al tercer rechazo por «ya usada», o si la
contraseña cambió mientras se comprobaba.

| Caso | Situación                         | Resultado                               |
|------|-----------------------------------|-----------------------------------------|
| G1   | el enlace vigente                 | True; ya no vale y se apunta el cambio  |
| G2   | otro enlace (uno anterior)        | False; el vigente sigue valiendo        |
| G3   | sin ningún enlace pedido          | False; nada cambia                      |
| V1   | vigente: el suyo y en plazo       | True                                    |
| V2   | el suyo pero caducado, u otro     | False                                   |

Se pasa el hash guardado, no el token: quien lo llama ya validó el enlace, y así el
dominio no calcula hashes del token fuera de `can_reset_password`.
"""

from datetime import timedelta
from unittest.mock import MagicMock

from src.config.dependencies.usuarios import get_reset_password_use_case
from src.config.rechazos_del_enlace_de_recuperacion import rechazos_del_enlace_de_recuperacion
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.token_hash import hash_del_enlace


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
    user.generate_password_reset_token()
    guardado = user.password_reset_token
    antes = user.updated_at

    assert user.gasta_el_enlace_de_recuperacion(guardado) is True
    assert user.password_reset_token is None
    assert user.reset_token_expires_at is None
    assert user.updated_at >= antes  # la fila cambió (/code-review)


def test_g2_otro_enlace_no_gasta_el_vigente():
    user = _usuaria()
    user.generate_password_reset_token()
    viejo = user.password_reset_token  # el hash guardado del primero
    user.generate_password_reset_token()
    vigente = user.password_reset_token

    assert user.gasta_el_enlace_de_recuperacion(viejo) is False
    assert user.tiene_vigente_el_enlace(vigente)


def test_g3_sin_enlace_no_cambia_nada():
    user = _usuaria()

    assert user.gasta_el_enlace_de_recuperacion(hash_del_enlace("cualquiera")) is False
    assert user.password_reset_token is None


def test_v1_el_enlace_guardado_y_en_plazo_es_vigente():
    user = _usuaria()
    user.generate_password_reset_token()

    assert user.tiene_vigente_el_enlace(user.password_reset_token) is True


def test_v2_caducado_u_otro_no_es_vigente():
    user = _usuaria()
    user.generate_password_reset_token()
    guardado = user.password_reset_token

    assert user.tiene_vigente_el_enlace(hash_del_enlace("otro")) is False
    assert (
        user.tiene_vigente_el_enlace(
            guardado, ahora=user.reset_token_expires_at + timedelta(seconds=1)
        )
        is False
    )


def test_la_app_le_pasa_el_tope_de_rechazos_a_la_recuperacion():
    caso = get_reset_password_use_case(
        uow=MagicMock(), email_service=MagicMock(), security_audit=MagicMock()
    )

    assert caso._rechazos is rechazos_del_enlace_de_recuperacion


def test_v3_sin_hash_pedido_no_es_vigente_ni_rompe():
    """Sin hash (None), como antes con el token: ni vale ni lanza otra cosa."""
    user = _usuaria()
    user.generate_password_reset_token()

    assert user.tiene_vigente_el_enlace(None) is False  # type: ignore[arg-type]
    assert user.can_reset_password(None) is False  # type: ignore[arg-type]
    assert user.gasta_el_enlace_de_recuperacion(None) is False  # type: ignore[arg-type]
    assert user.password_reset_token is not None
