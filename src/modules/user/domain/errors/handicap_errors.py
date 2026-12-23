"""
Handicap Domain Errors - Domain Layer

Define las excepciones relacionadas con el servicio de hándicap.
"""


class HandicapServiceError(Exception):
    """
    Error base para problemas con el servicio de hándicap.

    Todos los errores específicos de hándicap heredan de esta clase.
    """

    pass


class HandicapNotFoundError(HandicapServiceError):
    """
    El hándicap no fue encontrado para el jugador especificado.

    Se lanza cuando la búsqueda no devuelve resultados.
    """

    pass


class HandicapServiceUnavailableError(HandicapServiceError):
    """
    El servicio de hándicap no está disponible.

    Se lanza cuando hay problemas de conectividad o el servicio externo
    no responde correctamente.
    """

    pass


class FichaFederativaNoCompatibleError(HandicapServiceError):
    """
    La ficha que el jugador quiere confirmar no está entre las compatibles con su nombre.

    Las fichas se le ofrecen ya filtradas: solo llega aquí una petición que no
    salió de esa lista, o una ficha que la federación ha dejado de devolver.
    """
