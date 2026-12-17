"""
El 422 de las rutas de compartir no repite lo enviado (A24 del Kind, 17 dic).

`POST /shares {"theme": "azulito<script>"}` respondía el 422 de FastAPI, con
`"input": "azulito<script>"`. El caso A24 aprobado: 422 sin repetir el valor. Solo en las
rutas de compartir; el resto de la API sigue con el 422 de siempre.

| Caso | Situación                                      | Resultado                                  |
|------|------------------------------------------------|--------------------------------------------|
| V1   | Tema desconocido                               | 422 SHARE_NOT_SUPPORTED, sin el valor      |
| V2   | Tipo o alcance desconocido                     | 422 SHARE_NOT_SUPPORTED, sin el valor      |
| V3   | Campo de más / target_id que no es UUID        | 422 SHARE_NOT_SUPPORTED, sin el valor      |
| V4   | Una ruta de fuera de compartir                 | El 422 de FastAPI, como siempre            |
| V5   | Un cuerpo que no vale                          | Al log, el campo y el tipo; nunca el valor |
| V6   | El esquema OpenAPI del POST                    | Su 422 real: detail y error_code           |
"""

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from src.config.dependencies import get_create_share_use_case, get_current_user
from src.modules.share.infrastructure.api.v1 import share_routes

VALOR = "azulito<script>"
BUENO = {"kind": "STANDINGS", "scope": "OVERALL", "theme": "light"}


class _Cuerpo(BaseModel):
    theme: int


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(share_routes.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: None
    app.dependency_overrides[get_create_share_use_case] = lambda: None

    @app.post("/api/v1/otra")
    async def otra(cuerpo: _Cuerpo):
        return {"ok": True}

    return app


@pytest.mark.parametrize(
    "cuerpo",
    [
        BUENO | {"theme": VALOR},
        BUENO | {"kind": VALOR},
        BUENO | {"scope": VALOR},
        BUENO | {"target_id": VALOR},
        BUENO | {VALOR: 1},
        BUENO | {"language": VALOR * 10},
    ],
)
def test_v1_v3_invalid_share_body_is_422_without_the_value(cuerpo):
    """
    Given: un cuerpo con un valor (o un campo) que no vale
    When: se comparte
    Then: 422 con su código y su texto fijo, sin nada de lo enviado
    """
    respuesta = TestClient(_app()).post("/api/v1/shares", json=cuerpo)

    assert respuesta.status_code == 422
    assert respuesta.json() == {
        "detail": "Eso no se puede compartir así.",
        "error_code": "SHARE_NOT_SUPPORTED",
    }
    assert "azulito" not in respuesta.text


def test_v4_other_routes_keep_the_default_422():
    """
    Given: una ruta de fuera de compartir en la misma app
    When: se le manda un valor que no vale
    Then: el 422 de FastAPI de siempre (con su lista de errores)
    """
    respuesta = TestClient(_app()).post("/api/v1/otra", json={"theme": VALOR})

    assert respuesta.status_code == 422
    assert respuesta.json()["detail"][0]["input"] == VALOR


def test_v5_the_failing_fields_go_to_the_log_without_the_value(caplog):
    """
    Given: un tema desconocido y un campo de más
    When: se comparte
    Then: el log dice qué campo falló y de qué tipo (el de más, sin su nombre), nunca el valor
    """
    with caplog.at_level(logging.INFO, logger=share_routes.__name__):
        TestClient(_app()).post("/api/v1/shares", json=BUENO | {"theme": VALOR, VALOR: 1})

    registro = " ".join(r.getMessage() for r in caplog.records)
    assert "body.theme:enum" in registro
    assert "extra_forbidden" in registro
    assert "azulito" not in registro


def test_v6_openapi_declares_the_real_422_of_the_post():
    """
    Given: el esquema OpenAPI
    When: se mira el 422 de POST /shares
    Then: es el de verdad ({detail, error_code}, los dos texto), no el de FastAPI
    """
    esquema = _app().openapi()
    respuesta = esquema["paths"]["/api/v1/shares"]["post"]["responses"]["422"]
    ref = respuesta["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[-1]
    modelo = esquema["components"]["schemas"][ref]

    assert ref != "HTTPValidationError"
    assert modelo["required"] == ["detail", "error_code"]
    assert {c: v["type"] for c, v in modelo["properties"].items()} == {
        "detail": "string",
        "error_code": "string",
    }
