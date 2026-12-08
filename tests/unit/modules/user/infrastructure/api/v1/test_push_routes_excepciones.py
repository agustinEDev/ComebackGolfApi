"""
El 401 de las rutas del token de avisos es una excepción nueva cada vez (ADR-063).

Una excepción de módulo relanzada acumula su `__traceback__` de petición en petición y
retiene sus marcos, con el token del cuerpo dentro.
"""

from fastapi import HTTPException

from src.modules.user.infrastructure.api.v1.push_routes import sesion_que_ya_no_vale


def _lanzada() -> HTTPException:
    try:
        raise sesion_que_ya_no_vale()
    except HTTPException as error:
        return error


def test_session_rejection_is_a_new_exception_each_time():
    """
    Given: Dos peticiones rechazadas
    When: Se lanza el 401 de cada una
    Then: Son dos excepciones distintas, cada una con su propia traza, y un 401
    """
    primera, segunda = _lanzada(), _lanzada()

    assert primera is not segunda
    assert primera.__traceback__ is not segunda.__traceback__
    assert primera.__traceback__.tb_next is None
    assert primera.status_code == segunda.status_code == 401
