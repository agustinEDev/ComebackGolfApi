"""
La marca de reautenticación se gasta de una vez (BE #753, /code-review): comprobarla y
gastarla eran dos pasos, y dos vínculos a la vez pasaban los dos.
"""

from datetime import timedelta

from src.modules.user.infrastructure.security import reautenticacion

USUARIO = "00000000-0000-0000-0000-0000000000aa"


def test_a_mark_is_spent_only_once():
    marca = reautenticacion.emite(USUARIO)

    assert reautenticacion.gasta_si_vale(marca, USUARIO) is True
    assert reautenticacion.gasta_si_vale(marca, USUARIO) is False


def test_another_users_or_an_expired_mark_is_not_spent():
    ajena = reautenticacion.emite("00000000-0000-0000-0000-0000000000bb")
    caducada = reautenticacion.emite(USUARIO, dura=timedelta(seconds=-1))

    assert reautenticacion.gasta_si_vale(ajena, USUARIO) is False
    assert reautenticacion.gasta_si_vale(caducada, USUARIO) is False
    assert reautenticacion.gasta_si_vale(None, USUARIO) is False


def _cookies(response) -> list[str]:
    return [v.decode() for k, v in response.raw_headers if k == b"set-cookie"]


def test_the_mark_cookie_covers_all_auth_routes():
    """
    Given: Una marca nueva
    When: Se pone la cookie
    Then: Vale para todo /api/v1/auth (Google y Apple, ADR-060), y solo para eso
    """
    from fastapi import Response

    respuesta = Response()
    reautenticacion.pon_la_cookie(respuesta, reautenticacion.emite(USUARIO))

    (cookie,) = _cookies(respuesta)
    assert "Path=/api/v1/auth;" in cookie
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie


def test_deleting_the_mark_clears_the_new_and_the_old_path():
    """
    Given: Una marca puesta antes del cambio de ruta (Path=/api/v1/auth/google)
    When: Se borra la cookie
    Then: Se borra en las dos rutas
    """
    from fastapi import Response

    respuesta = Response()
    reautenticacion.borra_la_cookie(respuesta)

    rutas = sorted(c.split("Path=")[1].split(";")[0] for c in _cookies(respuesta))
    assert rutas == ["/api/v1/auth", "/api/v1/auth/google"]
    assert all("Max-Age=0" in c for c in _cookies(respuesta))
