"""
`k8s/scripts/check_config.py` nunca imprime un secreto (auditoría v2: CodeQL, py/clear-text-logging).

Imprimía la `SECRET_KEY` entera y los primeros 30 caracteres de `DATABASE_URL`, que
incluyen el usuario y parte de la contraseña. Ahora dice solo si están configurados.

| Caso | Variable     | Antes                    | Ahora                 |
|------|--------------|--------------------------|-----------------------|
| S1   | SECRET_KEY   | el valor entero          | «(configurada)»       |
| S2   | DATABASE_URL | 30 caracteres, con clave | «(configurada)»       |
| S3   | SECRET_KEY por defecto | error          | error (no cambia)     |
"""

import importlib.util
from pathlib import Path
from unittest.mock import patch

RUTA = Path(__file__).resolve().parents[3] / "k8s" / "scripts" / "check_config.py"
SECRETO = "s3cr3t-key-que-no-debe-salir-0123456789abcdef"
URL = "postgresql://usuario:contrasena-muy-secreta@host:5432/bd"


def _modulo():
    spec = importlib.util.spec_from_file_location("check_config_bajo_prueba", RUTA)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _salida(capsys, secret_key: str) -> str:
    modulo = _modulo()
    with (
        patch.object(modulo.settings, "SECRET_KEY", secret_key),
        patch.object(modulo.settings, "DATABASE_URL", URL),
    ):
        modulo.check_required_vars()
    return capsys.readouterr().out


def test_s1_no_imprime_la_secret_key(capsys):
    salida = _salida(capsys, SECRETO)

    assert SECRETO not in salida
    assert SECRETO[:8] not in salida


def test_s2_no_imprime_la_url_de_la_bd(capsys):
    salida = _salida(capsys, SECRETO)

    assert "usuario" not in salida
    assert "contrasena" not in salida
    assert "DATABASE_URL" in salida


def test_s3_la_clave_por_defecto_sigue_siendo_un_error(capsys):
    modulo = _modulo()
    with (
        patch.object(modulo.settings, "SECRET_KEY", "your-secret-key-change-in-production"),
        patch.object(modulo.settings, "DATABASE_URL", URL),
    ):
        total, pasan = modulo.check_required_vars()

    assert pasan < total
