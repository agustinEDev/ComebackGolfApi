"""
TLS hacia PostgreSQL, exigido por variable (auditoría v2, V-02).

Sin `sslmode` en la URL, asyncpg y psycopg2 intentan TLS y, si el servidor no lo da,
siguen sin cifrar. El Postgres de Render sí lo da (la copia del Mac entra por TLS 1.2),
así que en producción se exige con `DB_SSLMODE=require`. Por variable y no fijo: en
local y en el CI el Postgres no tiene TLS, y si algo fallara en Render basta con
quitarla. `require` cifra sin verificar el certificado: el nombre interno de Render
(`dpg-…-a`) no tiene por qué coincidir con el suyo.

| Caso | DB_SSLMODE            | API (asyncpg)              | Migraciones (psycopg2)       |
|------|-----------------------|----------------------------|------------------------------|
| T1   | sin definir o vacía   | como hoy: sin `ssl`        | como hoy: sin `sslmode`      |
| T2   | require               | ssl="require"              | sslmode="require"            |
| T3   | verify-full           | ssl="verify-full"          | sslmode="verify-full"        |
| T4   | REQUIRE (mayúsculas)  | ssl="require"              | sslmode="require"            |
| T5   | un valor que no vale  | error al arrancar          | error al arrancar            |
| T6   | la API, con require   | ssl junto a los tiempos límite (no los pisa)              |
"""

import pytest

from src.config.database import ajustes_de_la_conexion
from src.config.tls_de_la_bd import (
    ModoTlsNoValidoError,
    ajustes_tls_asyncpg,
    ajustes_tls_psycopg2,
    modo_tls_de_la_bd,
)


@pytest.mark.parametrize("valor", [None, "", "   "])
def test_t1_sin_variable_todo_sigue_como_hoy(valor):
    entorno = {} if valor is None else {"DB_SSLMODE": valor}

    assert modo_tls_de_la_bd(entorno) is None
    assert ajustes_tls_asyncpg(entorno) == {}
    assert ajustes_tls_psycopg2(entorno) == {}


@pytest.mark.parametrize(
    ("valor", "modo"),
    [("require", "require"), ("verify-full", "verify-full"), ("REQUIRE", "require")],
    ids=["T2", "T3", "T4"],
)
def test_t2_t4_el_modo_llega_a_los_dos_drivers(valor, modo):
    entorno = {"DB_SSLMODE": valor}

    assert ajustes_tls_asyncpg(entorno) == {"ssl": modo}
    assert ajustes_tls_psycopg2(entorno) == {"sslmode": modo}


@pytest.mark.parametrize("valor", ["si", "on", "allow", "disable"])
def test_t5_un_valor_que_no_vale_no_deja_arrancar(valor):
    # `disable` y `allow` tampoco: la variable solo sirve para endurecer, nunca para
    # quitar el TLS que hoy se intenta por defecto
    with pytest.raises(ModoTlsNoValidoError):
        modo_tls_de_la_bd({"DB_SSLMODE": valor})


def test_t6_la_api_lleva_el_tls_junto_a_los_tiempos_limite(monkeypatch):
    monkeypatch.setenv("DB_SSLMODE", "require")

    ajustes = ajustes_de_la_conexion()

    assert ajustes["ssl"] == "require"
    assert "statement_timeout" in ajustes["server_settings"]
