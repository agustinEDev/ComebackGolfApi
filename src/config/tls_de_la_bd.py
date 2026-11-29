"""
TLS hacia PostgreSQL, exigido por variable (auditoría v2, V-02).

Sin `sslmode` en la URL, asyncpg y psycopg2 intentan TLS y, si el servidor no lo da,
siguen sin cifrar: alguien en medio podía bajar la conexión a texto plano. El Postgres de
Render sí da TLS, así que en producción se exige con `DB_SSLMODE=require`.

Por variable y no fijo: el Postgres local y el del CI no tienen TLS, y si en Render algo
fallara basta con quitarla (Render despliega de nuevo y, si el arranque falla, se queda
con la versión anterior). `require` cifra sin verificar el certificado, porque el nombre
interno de Render (`dpg-…-a`) no tiene por qué coincidir con el del certificado. Solo se
admite `require`: los modos que verifican (`verify-ca`, `verify-full`) necesitan el
certificado de la autoridad dentro de la imagen y hoy harían fallar todas las conexiones.
El riesgo que queda (alguien dentro de la red privada de Render con un certificado falso)
está aceptado y escrito en la auditoría. La variable nunca sirve para quitar el TLS.
"""

import logging
import os
from collections.abc import Mapping

from src.config.arranque_seguro import en_desarrollo_declarado

logger = logging.getLogger(__name__)

VARIABLE = "DB_SSLMODE"
MODOS_QUE_EXIGEN_TLS = ("require",)


class ModoTlsNoValidoError(ValueError):
    """`DB_SSLMODE` con un valor que no exige TLS o que no existe: la API no arranca."""


def modo_tls_de_la_bd(entorno: Mapping[str, str] = os.environ) -> str | None:
    """
    El modo de `DB_SSLMODE`, en minúsculas, o None si no está: entonces cada driver hace
    lo de siempre.

    Raises:
        ModoTlsNoValidoError: Si tiene un valor que no es uno de los que exigen TLS
    """
    valor = (entorno.get(VARIABLE) or "").strip().lower()
    if not valor:
        return None
    if valor not in MODOS_QUE_EXIGEN_TLS:
        raise ModoTlsNoValidoError(
            f"{VARIABLE} must be one of {', '.join(MODOS_QUE_EXIGEN_TLS)}, got {valor!r}"
        )
    return valor


def ajustes_tls_asyncpg(entorno: Mapping[str, str] = os.environ) -> dict[str, str]:
    """Lo que se suma a `connect_args` de asyncpg (la API)."""
    modo = modo_tls_de_la_bd(entorno)
    return {"ssl": modo} if modo else {}


def ajustes_tls_psycopg2(entorno: Mapping[str, str] = os.environ) -> dict[str, str]:
    """Lo que se suma a `connect_args` de psycopg2 (las migraciones)."""
    modo = modo_tls_de_la_bd(entorno)
    return {"sslmode": modo} if modo else {}


def informa_del_tls_de_la_bd(entorno: Mapping[str, str] = os.environ) -> None:
    """
    Dice al arrancar si el TLS hacia Postgres está exigido. Fuera de desarrollo, sin
    `DB_SSLMODE` es un aviso: la conexión vuelve a `prefer` sin que nada lo diga, y quitar
    la variable es justo la marcha atrás documentada.
    """
    modo = modo_tls_de_la_bd(entorno)
    if modo:
        # Con print, como el resto del arranque de main.py: la app no configura el log y
        # un INFO no saldría en Render, y esta es la línea que confirma la release
        # (CodeRabbit en #100). El aviso de abajo sí sale: es un WARNING
        print(f"INFO:     TLS hacia PostgreSQL exigido ({VARIABLE}={modo})", flush=True)
    elif not en_desarrollo_declarado(entorno):
        logger.warning(
            "TLS hacia PostgreSQL sin exigir: falta %s=require (auditoría v2, V-02)", VARIABLE
        )
