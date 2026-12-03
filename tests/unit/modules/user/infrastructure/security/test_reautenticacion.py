"""
La marca de reautenticación se gasta de una vez (BE #753, /code-review): comprobarla y
gastarla eran dos pasos, y dos vínculos a la vez pasaban los dos.
"""

from datetime import timedelta

import pytest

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


# Revisor L4 (PR 7a): con la marca de la ruta de antes y la nueva a la vez
#   marcas en la cabecera          | resultado
#   vieja gastada; nueva buena     | vale (se gasta la nueva)
#   nueva buena; vieja gastada     | vale
#   dos buenas                     | vale, y solo se gasta una
#   ninguna buena                  | no vale


def _peticion(cabecera: str):
    from starlette.requests import Request

    return Request({"type": "http", "headers": [(b"cookie", cabecera.encode())]})


def test_marcas_de_reads_every_mark_of_the_raw_cookie_header():
    """
    Given: La cabecera Cookie con dos marcas y otras cookies
    When: Se leen las marcas
    Then: Las dos, en orden, y nada más
    """
    cabecera = (
        f"csrf_token=x; {reautenticacion.COOKIE}=a.b.c; otra=1; {reautenticacion.COOKIE}=d.e.f"
    )

    assert reautenticacion.marcas_de(_peticion(cabecera)) == ["a.b.c", "d.e.f"]


@pytest.mark.parametrize("orden", ["vieja primero", "nueva primero"])
def test_a_spent_old_mark_does_not_shadow_a_valid_new_one(orden):
    """
    Given: Una marca vieja ya gastada y una nueva buena
    When: Se gasta la que valga
    Then: Vale, en cualquier orden
    """
    vieja, nueva = reautenticacion.emite(USUARIO), reautenticacion.emite(USUARIO)
    assert reautenticacion.gasta_si_vale(vieja, USUARIO)
    marcas = [vieja, nueva] if orden == "vieja primero" else [nueva, vieja]

    assert reautenticacion.gasta_la_que_valga(marcas, USUARIO) is True
    assert reautenticacion.gasta_si_vale(nueva, USUARIO) is False


def test_two_valid_marks_spend_only_one():
    """
    Given: Dos marcas buenas
    When: Se gasta la que valga
    Then: Vale, y la segunda sigue sin gastar
    """
    primera, segunda = reautenticacion.emite(USUARIO), reautenticacion.emite(USUARIO)

    assert reautenticacion.gasta_la_que_valga([primera, segunda], USUARIO) is True
    assert reautenticacion.gasta_si_vale(segunda, USUARIO) is True


def test_no_valid_mark_does_not_pass():
    """Given marcas de otro, ninguna o basura / Then no vale."""
    ajena = reautenticacion.emite("00000000-0000-0000-0000-0000000000bb")

    assert reautenticacion.gasta_la_que_valga([ajena, "basura"], USUARIO) is False
    assert reautenticacion.gasta_la_que_valga([], USUARIO) is False
