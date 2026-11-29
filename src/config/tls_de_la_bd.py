"""
TLS hacia PostgreSQL, exigido por variable (auditoría v2, V-02).

Sin `sslmode` en la URL, asyncpg y psycopg2 intentan TLS y, si el servidor no lo da,
siguen sin cifrar: alguien en medio podía bajar la conexión a texto plano. El Postgres de
Render sí da TLS, así que en producción se exige con `DB_SSLMODE=require`.

Por variable y no fijo: el Postgres local y el del CI no tienen TLS, y si en Render algo
fallara basta con quitarla (Render despliega de nuevo y, si el arranque falla, se queda
con la versión anterior). `require` cifra sin verificar el certificado, porque el nombre
interno de Render (`dpg-…-a`) no tiene por qué coincidir con el del certificado; con el
certificado de su autoridad en la imagen se podría pasar a `verify-full`.
Solo admite modos que exigen TLS: la variable sirve para endurecer, nunca para apagarlo.
"""

import os
from collections.abc import Mapping

VARIABLE = "DB_SSLMODE"
MODOS_QUE_EXIGEN_TLS = ("require", "verify-ca", "verify-full")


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
