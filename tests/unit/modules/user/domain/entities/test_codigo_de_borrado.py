"""
El código para borrar una cuenta sin contraseña (solo Google), en la entidad (1 dic 2026).

| Caso | Situación                                  | Resultado                                   |
|------|--------------------------------------------|---------------------------------------------|
| K1   | se pide un código                          | se guarda su hash, 15 min y 0 fallos        |
| K2   | se pide otro                               | sustituye al anterior y pone los fallos a 0 |
| K3   | el código guardado, en plazo               | se gasta: ya no hay código                  |
| K4   | el guardado, caducado                      | no se gasta                                 |
| K5   | otro hash (uno anterior o ya gastado)      | no se gasta                                 |
| K6   | un fallo                                   | suma uno; el código sigue                   |
| K7   | el quinto fallo                            | el código se anula                          |
| K8   | un fallo con un hash que ya no es el suyo  | no cuenta                                   |
| K9   | el código casa / no casa con su hash       | True / False; el hash no es el código       |

El dominio recibe el hash ya calculado (bcrypt, fuera de la transacción, BE #283).
"""

from datetime import timedelta

from src.modules.user.domain.entities.user import (
    DELETION_CODE_LIFETIME,
    MAX_DELETION_CODE_ATTEMPTS,
    User,
)
from src.modules.user.domain.value_objects.codigo_de_borrado import (
    codigo_casa,
    genera_el_codigo,
    hash_del_codigo,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

AHORA = ahora_utc_sin_zona()


def _sin_contrasena() -> User:
    return User.create_from_oauth(
        first_name="Ana", last_name="Google", email_str="ana.g@example.com"
    )


def test_k1_pedir_un_codigo_guarda_su_hash_con_15_minutos_y_sin_fallos():
    """
    Given: Una cuenta sin código
    When: Se guarda el hash de uno nuevo
    Then: Queda ese hash, caduca en 15 minutos y lleva 0 fallos
    """
    user = _sin_contrasena()

    user.guarda_el_codigo_de_borrado("hash-1", AHORA)

    assert user.deletion_code_hash == "hash-1"
    assert user.deletion_code_expires_at == AHORA + timedelta(minutes=15)
    assert timedelta(minutes=15) == DELETION_CODE_LIFETIME
    assert user.deletion_code_attempts == 0


def test_k2_pedir_otro_sustituye_al_anterior_y_pone_los_fallos_a_cero():
    """
    Given: Un código con dos fallos
    When: Se pide otro
    Then: Vale el nuevo, con los fallos a cero
    """
    user = _sin_contrasena()
    user.guarda_el_codigo_de_borrado("hash-1", AHORA)
    user.apunta_un_fallo_del_codigo("hash-1")
    user.apunta_un_fallo_del_codigo("hash-1")

    user.guarda_el_codigo_de_borrado("hash-2", AHORA)

    assert user.deletion_code_hash == "hash-2"
    assert user.deletion_code_attempts == 0


def test_k3_el_codigo_vigente_se_gasta_y_ya_no_queda_ninguno():
    """
    Given: Un código en plazo
    When: Se gasta con su hash
    Then: True, y la cuenta se queda sin código (no se puede usar dos veces)
    """
    user = _sin_contrasena()
    user.guarda_el_codigo_de_borrado("hash-1", AHORA)

    assert user.gasta_el_codigo_de_borrado("hash-1", AHORA + timedelta(minutes=14)) is True
    assert user.deletion_code_hash is None
    assert user.deletion_code_expires_at is None
    assert user.gasta_el_codigo_de_borrado("hash-1", AHORA) is False


def test_k4_un_codigo_caducado_no_se_gasta():
    """
    Given: Un código de hace más de 15 minutos
    When: Se intenta gastar
    Then: False, y no vale
    """
    user = _sin_contrasena()
    user.guarda_el_codigo_de_borrado("hash-1", AHORA)

    assert (
        user.gasta_el_codigo_de_borrado("hash-1", AHORA + timedelta(minutes=15, seconds=1)) is False
    )
    assert user.codigo_de_borrado_vigente(AHORA + timedelta(minutes=16)) is None
    assert user.codigo_de_borrado_vigente(AHORA + timedelta(minutes=14)) == "hash-1"


def test_k5_otro_hash_no_gasta_el_codigo():
    """
    Given: Un código vigente
    When: Se intenta gastar con otro hash (uno anterior)
    Then: False, y el vigente sigue
    """
    user = _sin_contrasena()
    user.guarda_el_codigo_de_borrado("hash-2", AHORA)

    assert user.gasta_el_codigo_de_borrado("hash-1", AHORA) is False
    assert user.deletion_code_hash == "hash-2"


def test_k6_un_fallo_suma_uno_y_el_codigo_sigue():
    """
    Given: Un código vigente
    When: Se apunta un fallo
    Then: Un fallo, el código sigue y no se anula
    """
    user = _sin_contrasena()
    user.guarda_el_codigo_de_borrado("hash-1", AHORA)

    anulado = user.apunta_un_fallo_del_codigo("hash-1")

    assert anulado is False
    assert user.deletion_code_attempts == 1
    assert user.deletion_code_hash == "hash-1"


def test_k7_el_quinto_fallo_anula_el_codigo():
    """
    Given: Un código con cuatro fallos
    When: Se apunta el quinto
    Then: El código se anula: ni el bueno vale ya
    """
    user = _sin_contrasena()
    user.guarda_el_codigo_de_borrado("hash-1", AHORA)
    for _ in range(MAX_DELETION_CODE_ATTEMPTS - 1):
        assert user.apunta_un_fallo_del_codigo("hash-1") is False

    assert user.apunta_un_fallo_del_codigo("hash-1") is True
    assert MAX_DELETION_CODE_ATTEMPTS == 5
    assert user.deletion_code_hash is None
    assert user.gasta_el_codigo_de_borrado("hash-1", AHORA) is False


def test_k8_un_fallo_contra_un_codigo_que_ya_no_es_el_suyo_no_cuenta():
    """
    Given: Un código nuevo pedido mientras se comprobaba el anterior
    When: Se apunta el fallo del anterior
    Then: No cuenta contra el nuevo
    """
    user = _sin_contrasena()
    user.guarda_el_codigo_de_borrado("hash-2", AHORA)

    assert user.apunta_un_fallo_del_codigo("hash-1") is False
    assert user.deletion_code_attempts == 0


def test_k9_el_codigo_casa_con_su_hash_y_no_con_otro():
    """
    Given: Un código de 6 cifras y su hash
    When: Se comprueban el bueno y otro
    Then: Casa el bueno; el hash no es el código en claro
    """
    codigo = genera_el_codigo()
    guardado = hash_del_codigo(codigo)

    assert len(codigo) == 6 and codigo.isdigit()
    assert guardado != codigo
    assert codigo_casa(codigo, guardado) is True
    otro = f"{(int(codigo) + 1) % 1_000_000:06d}"
    assert codigo_casa(otro, guardado) is False


# --- La baja pedida (deletion_requested_at), revisión del 1 dic 2026 ---------------------


def test_apuntar_la_baja_pedida_usa_la_misma_hora_para_updated_at():
    """
    Given: Una cuenta
    When: Se apunta la baja pedida con una hora dada
    Then: deletion_requested_at y updated_at son esa misma hora (la del reloj inyectado)
    """
    user = _sin_contrasena()
    hora = AHORA - timedelta(days=3)

    user.apunta_la_baja_pedida(hora)

    assert user.deletion_requested_at == hora
    assert user.updated_at == hora


def test_reactivar_la_cuenta_quita_la_baja_pedida():
    """
    Given: Una cuenta desactivada con la baja pedida apuntada
    When: Se reactiva
    Then: Ya no tiene la baja pedida: no sale en la consulta de supresiones pendientes
    """
    user = _sin_contrasena()
    user.deactivate()
    user.apunta_la_baja_pedida(AHORA)

    user.reactivate()

    assert user.deletion_requested_at is None
