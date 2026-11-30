"""
Las cookies de sesión, solo para la API (auditoría v2, V-08).

Las de acceso y refresh iban con `Domain=.comebackgolf.com`: el navegador las mandaba
también a `www` (el hosting estático) y a cualquier otro subdominio. Solo la de CSRF lo
necesita, porque la web la lee. En producción pasan a `__Host-access_token` y
`__Host-refresh_token`: el prefijo obliga al navegador a guardarlas sin `Domain`, con
`Secure` y `Path=/`, solo para el host de la API. Las viejas se borran al poner las
nuevas, y la de refresh vieja vale una vez para pasar a las nuevas sin cerrar la sesión
de nadie. En desarrollo (sin HTTPS, donde `__Host-` no se admite) todo sigue igual.

| Caso | Entorno     | Qué                                  | Esperado                                      |
|------|-------------|--------------------------------------|-----------------------------------------------|
| K1   | producción  | poner la de acceso                   | `__Host-access_token`, sin Domain, Secure, Path=/ |
| K2   | producción  | poner la de refresh                  | `__Host-refresh_token`, sin Domain, Secure       |
| K3   | producción  | poner las nuevas                     | borra las viejas del dominio padre             |
| K4   | producción  | leer el acceso                       | solo la nueva; la vieja no vale                |
| K5   | producción  | leer el refresh                      | la nueva; si no está, la vieja (una vez)       |
| K6   | producción  | cerrar sesión                        | borra las nuevas y las viejas                  |
| K7   | producción  | la de CSRF                           | sigue en el dominio padre (la web la lee)      |
| K8   | desarrollo  | poner y leer                         | nombres y dominio de siempre                   |
"""

from fastapi import Response
from starlette.requests import Request

from src.shared.infrastructure.security import cookie_handler as cookies

DOMINIO = ".comebackgolf.com"


def _produccion(monkeypatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setattr(cookies, "get_cookie_domain", lambda: DOMINIO)


def _cabeceras(respuesta: Response) -> list[str]:
    return [v.decode() for k, v in respuesta.raw_headers if k == b"set-cookie"]


def _de(cabeceras: list[str], nombre: str) -> list[str]:
    return [c for c in cabeceras if c.startswith(f"{nombre}=")]


def _peticion(cookies_del_navegador: dict[str, str]) -> Request:
    cabecera = "; ".join(f"{k}={v}" for k, v in cookies_del_navegador.items())
    return Request({"type": "http", "headers": [(b"cookie", cabecera.encode())]})


def test_k1_la_de_acceso_va_solo_al_host_de_la_api(monkeypatch):
    """
    Given: producción
    When: se pone la cookie de acceso
    Then: se llama __Host-access_token y va sin Domain, con Secure y Path=/
    """
    _produccion(monkeypatch)
    respuesta = Response()

    cookies.set_auth_cookie(respuesta, "tok")

    [nueva] = _de(_cabeceras(respuesta), "__Host-access_token")
    assert "Domain" not in nueva
    assert "Secure" in nueva
    assert "Path=/" in nueva
    assert "HttpOnly" in nueva


def test_k2_la_de_refresh_va_solo_al_host_de_la_api(monkeypatch):
    """
    Given: producción
    When: se pone la cookie de refresh
    Then: se llama __Host-refresh_token y va sin Domain, con Secure
    """
    _produccion(monkeypatch)
    respuesta = Response()

    cookies.set_refresh_token_cookie(respuesta, "ref")

    [nueva] = _de(_cabeceras(respuesta), "__Host-refresh_token")
    assert "Domain" not in nueva
    assert "Secure" in nueva


def test_k3_poner_las_nuevas_borra_las_viejas_del_dominio_padre(monkeypatch):
    """
    Given: producción y un navegador con las cookies viejas en .comebackgolf.com
    When: se ponen las nuevas
    Then: la misma respuesta borra las viejas de ese dominio
    """
    _produccion(monkeypatch)
    respuesta = Response()

    cookies.set_auth_cookie(respuesta, "tok")
    cookies.set_refresh_token_cookie(respuesta, "ref")

    cabeceras = _cabeceras(respuesta)
    for vieja in ("access_token", "refresh_token"):
        [borrado] = _de(cabeceras, vieja)
        assert f"Domain={DOMINIO}" in borrado
        assert "Max-Age=0" in borrado


def test_k4_el_acceso_viejo_ya_no_vale(monkeypatch):
    """
    Given: producción y un navegador que solo tiene la cookie de acceso vieja
    When: se lee el token de acceso
    Then: no hay ninguno (el front refresca y recibe las nuevas)
    """
    _produccion(monkeypatch)

    assert cookies.read_access_token(_peticion({"access_token": "viejo"})) is None
    assert cookies.read_access_token(_peticion({"__Host-access_token": "nuevo"})) == "nuevo"


def test_k5_el_refresh_viejo_vale_para_pasar_a_las_nuevas(monkeypatch, caplog):
    """
    Given: producción
    When: se lee el refresh con la nueva, con las dos o solo con la vieja
    Then: manda la nueva; sin ella, la vieja, para no cerrar la sesión de nadie
    """
    _produccion(monkeypatch)

    assert cookies.read_refresh_token(_peticion({"__Host-refresh_token": "n"})) == "n"
    ambas = _peticion({"__Host-refresh_token": "n", "refresh_token": "v"})
    assert cookies.read_refresh_token(ambas) == "n"
    with caplog.at_level("WARNING", logger=cookies.__name__):
        assert cookies.read_refresh_token(_peticion({"refresh_token": "v"})) == "v"
    # Cada uso de la vieja queda en el log, para saber cuándo quitarla (ADR-056)
    assert "Legacy refresh cookie accepted" in caplog.text
    assert cookies.read_refresh_token(_peticion({})) is None


def test_k6_cerrar_sesion_borra_las_nuevas_y_las_viejas(monkeypatch):
    """
    Given: producción
    When: se borran las cookies de sesión
    Then: salen los cuatro borrados: las nuevas sin Domain y las viejas con él
    """
    _produccion(monkeypatch)
    respuesta = Response()

    cookies.delete_auth_cookie(respuesta)
    cookies.delete_refresh_token_cookie(respuesta)

    cabeceras = _cabeceras(respuesta)
    for nueva in ("__Host-access_token", "__Host-refresh_token"):
        [borrado] = _de(cabeceras, nueva)
        assert "Domain" not in borrado
        assert "Max-Age=0" in borrado
    for vieja in ("access_token", "refresh_token"):
        [borrado] = _de(cabeceras, vieja)
        assert f"Domain={DOMINIO}" in borrado


def test_k7_la_de_csrf_sigue_en_el_dominio_padre(monkeypatch):
    """
    Given: producción
    When: se pone la cookie de CSRF
    Then: sigue con Domain=.comebackgolf.com y su nombre: la web tiene que leerla
    """
    _produccion(monkeypatch)
    respuesta = Response()

    cookies.set_csrf_cookie(respuesta, "csrf")

    [csrf] = _de(_cabeceras(respuesta), "csrf_token")
    assert f"Domain={DOMINIO}" in csrf


def test_k8_en_desarrollo_todo_sigue_igual(monkeypatch):
    """
    Given: desarrollo (sin HTTPS: __Host- no se admitiría)
    When: se ponen y se leen las cookies de sesión
    Then: los nombres de siempre, sin borrar nada más
    """
    monkeypatch.setenv("ENVIRONMENT", "development")
    respuesta = Response()

    cookies.set_auth_cookie(respuesta, "tok")
    cookies.set_refresh_token_cookie(respuesta, "ref")

    cabeceras = _cabeceras(respuesta)
    assert len(_de(cabeceras, "access_token")) == 1
    assert len(_de(cabeceras, "refresh_token")) == 1
    assert not [c for c in cabeceras if c.startswith("__Host-")]
    assert cookies.read_access_token(_peticion({"access_token": "t"})) == "t"
    assert cookies.read_refresh_token(_peticion({"refresh_token": "r"})) == "r"
