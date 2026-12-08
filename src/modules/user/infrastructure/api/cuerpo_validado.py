"""
El cuerpo JSON de una petición, validado sin repetir nada de lo recibido en el 422.

FastAPI rellena el 422 con lo que llegó (`input`), y el nombre de un campo de más también
lo escribe quien llama. Las rutas que reciben algo sensible (el token de avisos, ADR-063;
la zona horaria, ADR-064) validan su cuerpo con esto en vez de declararlo como parámetro.
"""

from typing import Any, TypeVar

from fastapi import HTTPException, Request, status
from pydantic import BaseModel, ValidationError

Modelo = TypeVar("Modelo", bound=BaseModel)


def _sin_lo_recibido(error: ValidationError) -> list[dict[str, Any]]:
    """Los errores sin el valor (`input`) ni su contexto; un campo de más, sin su nombre."""
    errores = error.errors(include_url=False, include_context=False, include_input=False)
    detalle: list[dict[str, Any]] = []
    for uno in errores:
        limpio = dict(uno)
        if limpio["type"] == "extra_forbidden":
            limpio["loc"] = ("body",)
        detalle.append(limpio)
    return detalle


async def cuerpo_validado(modelo: type[Modelo], request: Request) -> Modelo:
    """
    El cuerpo, validado con `modelo`.

    Raises:
        HTTPException: 422 con los errores sin lo recibido, o si no es JSON (mal formado o
            anidado hasta reventar la pila del analizador: nunca un 500)
    """
    try:
        return modelo.model_validate(await request.json())
    except ValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=_sin_lo_recibido(error)
        ) from None
    except (ValueError, RecursionError):
        # `JSONDecodeError` y `UnicodeDecodeError` son ValueError
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="The body must be JSON."
        ) from None
