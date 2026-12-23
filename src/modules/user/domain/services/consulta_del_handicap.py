"""
Consulta del hándicap federativo - Domain Layer

La ÚNICA regla de cómo se le pregunta a la federación por el hándicap de una
cuenta. La usan todos los que preguntan (el alta, el refresco al entrar, el
botón del perfil, la actualización de varios y las competiciones): una regla
repetida en seis sitios acaba dando hándicaps distintos según por dónde se entre.
"""

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.services.handicap_service import HandicapService


async def handicap_federativo(handicap_service: HandicapService, user: User) -> float | None:
    """
    El hándicap del jugador según la federación, o None si no lo da.

    Con ficha confirmada se pregunta por su licencia, que es la clave estable:
    el nombre de la cuenta ya no tiene que coincidir con el de la ficha. Sin
    ella, por el nombre legal, y solo vale la ficha de nombre idéntico.

    Raises:
        HandicapServiceUnavailableError: Si la federación no responde
    """
    licencia = user.rfeg_licence
    if licencia is None:
        return await handicap_service.search_handicap(user.get_full_name())
    ficha = await handicap_service.buscar_por_licencia(licencia)
    return ficha.handicap if ficha is not None else None
