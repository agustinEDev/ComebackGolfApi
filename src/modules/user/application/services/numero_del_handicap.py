"""
El hándicap que falta cuenta en el número del icono («Requiere tu atención», ADR-063):
ponerlo (o quedarse sin él) lo cambia. Solo entonces se encola el aviso silencioso, en la
misma transacción que el cambio; un hándicap que solo cambia de valor no lo mueve.
"""

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.aviso_push import AvisoPush


def numero_si_cambia_el_hueco(user: User, tenia_handicap: bool) -> list[AvisoPush]:
    """Un BADGE si el usuario pasó de no tener hándicap a tenerlo, o al revés."""
    if tenia_handicap == (user.handicap is not None):
        return []
    return [AvisoPush.numero(user.id)]


def numero_si_cambia_lo_del_handicap(user: User, pedia_atencion: bool) -> list[AvisoPush]:
    """
    Un BADGE si su hándicap pasó de pedir atención a no pedirla, o al revés.

    Pide atención sin hándicap o con el aviso de la ficha federativa encendido
    (`User.handicap_pide_atencion`, ADR-070): las dos cosas cuentan una sola vez, así que
    quien pone el hándicap pero sigue con el aviso encendido no mueve el número.
    """
    if pedia_atencion == user.handicap_pide_atencion:
        return []
    return [AvisoPush.numero(user.id)]
