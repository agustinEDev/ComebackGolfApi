"""
Consulta del hándicap federativo - Domain Layer

La ÚNICA regla de cómo se le pregunta a la federación por el hándicap de una
cuenta. La usan todos los que preguntan (el alta, el refresco al entrar, el
botón del perfil, la actualización de varios y las competiciones): una regla
repetida en seis sitios acaba dando hándicaps distintos según por dónde se entre.
"""

from dataclasses import dataclass

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.services.handicap_service import HandicapService


@dataclass(frozen=True)
class RespuestaFederativa:
    """
    Lo que contestó la federación sobre una cuenta.

    Son TRES resultados, no dos: no le tiene, le tiene sin hándicap legible, o le
    tiene con hándicap. Juntar los dos primeros en un None encendía el aviso «Confirma
    tu ficha» a quien ya la había confirmado y cuya ficha no trae hándicap.
    """

    le_tiene: bool
    handicap: float | None = None


async def handicap_federativo(handicap_service: HandicapService, user: User) -> RespuestaFederativa:
    """
    Lo que dice la federación del jugador: si le tiene y con qué hándicap.

    Con ficha confirmada se pregunta por su licencia, que es la clave estable:
    el nombre de la cuenta ya no tiene que coincidir con el de la ficha. Sin
    ella, por el nombre legal, y solo vale la ficha de nombre idéntico CON
    hándicap: por nombre no se distingue «no está» de «está sin hándicap», y
    ahí el aviso le lleva a confirmar su ficha, que es lo que lo arregla.

    Raises:
        HandicapServiceUnavailableError: Si la federación no responde
    """
    licencia = user.rfeg_licence
    if licencia is None:
        handicap = await handicap_service.search_handicap(user.get_full_name())
        return RespuestaFederativa(le_tiene=handicap is not None, handicap=handicap)
    ficha = await handicap_service.buscar_por_licencia(licencia)
    if ficha is None:
        return RespuestaFederativa(le_tiene=False)
    return RespuestaFederativa(le_tiene=True, handicap=ficha.handicap)
