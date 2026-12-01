"""Excepciones compartidas de la capa de aplicacion del modulo Social."""


class FriendshipNotFoundError(Exception):
    """La relacion de amistad no existe."""

    pass


class AddresseeNotFoundError(Exception):
    """El usuario destinatario (addressee_id) no existe."""

    pass


class NotFriendshipParticipantError(Exception):
    """El usuario no participa en esta relacion de amistad."""

    pass


class NotAddresseeError(Exception):
    """El usuario no es el destinatario de la solicitud de amistad."""

    pass


class ProfileNotVisibleError(Exception):
    """
    El jugador pedido no esta: no existe o esta dado de baja.

    **Se traduce a 404.** No cubre el caso de "existe pero no sois amigos": la
    ficha minima de un jugador (nombre, apellidos y foto) la ve cualquier
    usuario registrado, porque los jugadores se buscan por nombre y hay que
    poder reconocer a alguien antes de mandarle una solicitud.
    """

    pass


class ProfileGalleryFullError(Exception):
    """
    La galeria ya tiene el maximo de fotos.

    Se rechaza la subida en lugar de borrar la mas antigua para hacer sitio. Los
    avatares si podan, porque son historial de una misma cosa; aqui cada foto es
    una decision del jugador y quitarle una sin avisar seria perderle contenido.
    """

    pass


class PhotoNotFoundError(Exception):
    """La foto pedida no existe, o no es de quien intenta manejarla."""

    pass


class ActivityNotVisibleError(Exception):
    """
    La actividad de ese jugador es privada para quien pregunta.

    **Se traduce a 403 y no a 404**, al contrario que el perfil. Aqui un 403 no
    filtra nada: la ficha minima del jugador ya es visible, asi que su
    existencia no es ningun secreto que proteger. Fingir un 404 solo confundiria
    al cliente, que acaba de recibir el perfil de esa misma persona.
    """

    pass


class GamesTogetherNotVisibleError(Exception):
    """
    Las partidas juntos y el cara a cara con ese jugador son solo para amigos.

    **Se traduce a 403**, como la actividad: la ficha minima ya es visible, asi
    que su existencia no es ningun secreto.
    """

    pass


class ReportedPlayerNotFoundError(Exception):
    """
    El jugador denunciado no existe, está desactivado o ha bloqueado a quien denuncia
    (1 dic 2026). Se traduce a 404 en los tres casos: no delata ni la baja ni el bloqueo.
    """

    error_code = "USER_NOT_FOUND"


class ReporterNotFoundError(Exception):
    """
    La cuenta de quien denuncia ya no está (se borró a mitad de la petición, 1 dic 2026).
    No es que falte el denunciado: la ruta responde 401, como una sesión sin cuenta.
    """


class ReportLimitReachedError(Exception):
    """
    Quien denuncia ya ha hecho 10 denuncias en 24 horas (1 dic 2026). Se traduce a 429
    con REPORT_LIMIT_REACHED: no se guarda ni se avisa.
    """

    error_code = "REPORT_LIMIT_REACHED"
