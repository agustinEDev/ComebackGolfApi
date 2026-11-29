"""
TLS hacia PostgreSQL, exigido por variable (auditoría v2, V-02).

Sin `sslmode` en la URL, asyncpg y psycopg2 intentan TLS y, si el servidor no lo da,
siguen sin cifrar. El Postgres de Render sí lo da (la copia del Mac entra por TLS 1.2),
así que en producción se exige con `DB_SSLMODE=require`. Por variable y no fijo: en
local y en el CI el Postgres no tiene TLS, y si algo fallara en Render basta con
quitarla. Solo `require`: los modos que verifican necesitan el certificado de la
autoridad en la imagen y hoy romperían todas las conexiones.

| Caso | DB_SSLMODE                | API (asyncpg)       | Migraciones (psycopg2) |
|------|---------------------------|---------------------|------------------------|
| T1   | sin definir o vacía       | como hoy: sin `ssl` | como hoy: sin `sslmode`|
| T2   | require / REQUIRE         | ssl="require"       | sslmode="require"      |
| T3   | verify-full, prefer, ...  | error al arrancar   | error al arrancar      |
| T4   | la API, con require       | ssl junto a los tiempos límite (no los pisa)  |
| T5   | producción sin la variable| aviso en el log al arrancar                   |
"""

import logging

import pytest

from src.config.database import ajustes_de_la_conexion
from src.config.tls_de_la_bd import (
    ModoTlsNoValidoError,
    ajustes_tls_asyncpg,
    ajustes_tls_psycopg2,
    informa_del_tls_de_la_bd,
    modo_tls_de_la_bd,
)


@pytest.mark.parametrize("valor", [None, "", "   "])
def test_tls_sin_variable_deja_los_drivers_como_estaban(valor):
    """
    Given: DB_SSLMODE sin definir o vacía
    When: se calculan los ajustes de los dos drivers
    Then: no se añade nada (local y CI siguen sin TLS)
    """
    entorno = {} if valor is None else {"DB_SSLMODE": valor}

    assert modo_tls_de_la_bd(entorno) is None
    assert ajustes_tls_asyncpg(entorno) == {}
    assert ajustes_tls_psycopg2(entorno) == {}


@pytest.mark.parametrize("valor", ["require", "REQUIRE", " require "])
def test_tls_con_require_llega_a_los_dos_drivers(valor):
    """
    Given: DB_SSLMODE=require, en cualquier mayúscula y con espacios
    When: se calculan los ajustes de los dos drivers
    Then: asyncpg recibe ssl="require" y psycopg2 sslmode="require"
    """
    entorno = {"DB_SSLMODE": valor}

    assert ajustes_tls_asyncpg(entorno) == {"ssl": "require"}
    assert ajustes_tls_psycopg2(entorno) == {"sslmode": "require"}


@pytest.mark.parametrize("valor", ["verify-full", "verify-ca", "prefer", "allow", "disable", "si"])
def test_tls_con_otro_valor_no_deja_arrancar(valor):
    """
    Given: un valor que quitaría el TLS (prefer, allow, disable), que no existe, o que
           verificaría sin el certificado de la autoridad en la imagen (verify-*)
    When: se lee el modo
    Then: error: la API y las migraciones no arrancan, y Render sigue con la anterior
    """
    with pytest.raises(ModoTlsNoValidoError):
        modo_tls_de_la_bd({"DB_SSLMODE": valor})


def test_tls_en_la_api_va_junto_a_los_tiempos_limite(monkeypatch):
    """
    Given: DB_SSLMODE=require
    When: se calculan los ajustes de la conexión de la API
    Then: llevan el ssl y siguen llevando los tiempos límite
    """
    monkeypatch.setenv("DB_SSLMODE", "require")

    ajustes = ajustes_de_la_conexion()

    assert ajustes["ssl"] == "require"
    assert "statement_timeout" in ajustes["server_settings"]


def test_tls_sin_variable_en_produccion_avisa_al_arrancar(caplog):
    """
    Given: producción sin DB_SSLMODE (quitarla es la marcha atrás documentada)
    When: arranca la API
    Then: un aviso en el log, para que no se quede sin TLS exigido sin que nadie lo vea
    """
    with caplog.at_level(logging.WARNING, logger="src.config.tls_de_la_bd"):
        informa_del_tls_de_la_bd({"ENVIRONMENT": "production"})

    assert "DB_SSLMODE=require" in caplog.text


def test_tls_exigido_lo_confirma_en_la_salida_del_arranque(capsys):
    """
    Given: DB_SSLMODE=require
    When: arranca la API
    Then: la confirmación sale en la salida estándar (un INFO del log no saldría en
          Render, porque la app no configura el log: CodeRabbit en #100)
    """
    informa_del_tls_de_la_bd({"DB_SSLMODE": "require", "ENVIRONMENT": "production"})

    assert "TLS hacia PostgreSQL exigido (DB_SSLMODE=require)" in capsys.readouterr().out
