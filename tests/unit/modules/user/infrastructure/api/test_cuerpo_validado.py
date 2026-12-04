"""
El cuerpo validado de las rutas que no deben repetir lo recibido (token de avisos y
preferencias, ADR-063 y ADR-064).

| Caso | Cuerpo                              | Resultado                                        |
|------|-------------------------------------|--------------------------------------------------|
| C1   | válido                              | el modelo                                        |
| C2   | un valor que no vale                | 422 sin el valor (`input`) ni su contexto        |
| C3   | un campo de más                     | 422 con `loc` en el cuerpo, sin su nombre        |
| C4   | no es JSON, o anidado sin fin       | 422 «The body must be JSON.»                     |
"""

import pytest
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from src.modules.user.infrastructure.api.cuerpo_validado import cuerpo_validado

pytestmark = pytest.mark.asyncio


class _Modelo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nombre: str = Field(..., max_length=5)


class _Peticion:
    """Lo que la función usa de la petición: `json()`."""

    def __init__(self, cuerpo=None, error: Exception | None = None):
        self._cuerpo, self._error = cuerpo, error

    async def json(self):
        if self._error is not None:
            raise self._error
        return self._cuerpo


async def _rechazo(peticion) -> HTTPException:
    with pytest.raises(HTTPException) as error:
        await cuerpo_validado(_Modelo, peticion)
    assert error.value.status_code == 422
    return error.value


async def test_cuerpo_validado_valid_body_returns_the_model():
    """Given un cuerpo válido / When se valida / Then el modelo (C1)."""
    assert (await cuerpo_validado(_Modelo, _Peticion({"nombre": "Ana"}))).nombre == "Ana"


async def test_cuerpo_validado_invalid_value_is_422_without_the_value():
    """Given un valor demasiado largo / When se valida / Then 422 sin el valor (C2)."""
    error = await _rechazo(_Peticion({"nombre": "secreto-largo"}))

    assert "secreto-largo" not in str(error.detail)
    assert error.detail[0]["loc"] == ("nombre",)


async def test_cuerpo_validado_extra_field_is_422_without_its_name():
    """Given un campo de más / When se valida / Then 422, `loc` en el cuerpo (C3)."""
    error = await _rechazo(_Peticion({"nombre": "Ana", "campo_de_mas_secreto": 1}))

    assert "campo_de_mas_secreto" not in str(error.detail)
    assert error.detail[0]["loc"] == ("body",)


@pytest.mark.parametrize("fallo", [ValueError("no es JSON"), RecursionError()])
async def test_cuerpo_validado_not_json_is_422(fallo):
    """Given algo que no es JSON o anidado sin fin / When se valida / Then 422 (C4)."""
    error = await _rechazo(_Peticion(error=fallo))

    assert error.detail == "The body must be JSON."
