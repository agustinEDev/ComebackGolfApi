"""
La excepción del aviso de Pillow en Dependency Review se apoya en que no se usa `ImageMath`.

| Caso | Situación                                         | Resultado                         |
|------|---------------------------------------------------|-----------------------------------|
| P1   | El código de la aplicación y sus guiones          | Ninguno nombra `ImageMath`        |
| P2   | El workflow exceptúa GHSA-rr9w-vmjp-9cg9          | Mientras Pillow siga en <= 13.0.0 |

El aviso GHSA-rr9w-vmjp-9cg9 (22 dic 2026) afecta a `PIL.ImageMath` en Pillow <= 13.0.0 y no
tiene versión corregida. Si alguien empieza a usar `ImageMath`, o si Pillow sube de versión,
la excepción deja de estar justificada y este test lo dice.
"""

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
AVISO = "GHSA-rr9w-vmjp-9cg9"


def test_p1_no_code_uses_imagemath():
    """
    Given: el código de `src/`, `scripts/` y `main.py`
    Then: ninguno nombra `ImageMath`, la parte de Pillow a la que afecta el aviso exceptuado
    """
    ficheros = [RAIZ / "main.py", *(RAIZ / "src").rglob("*.py"), *(RAIZ / "scripts").rglob("*.py")]

    con_imagemath = [str(f.relative_to(RAIZ)) for f in ficheros if "ImageMath" in f.read_text()]

    assert con_imagemath == []


def test_p2_the_exception_only_lives_while_pillow_has_no_fix():
    """
    Given: el workflow, que exceptúa el aviso, y la versión fijada de Pillow
    Then: la excepción sigue ahí solo mientras Pillow esté en la 13.0.0 o menos: al subirla,
          hay que mirar si la versión nueva lo corrige y quitar la excepción
    """
    workflow = (RAIZ / ".github/workflows/ci_cd_pipeline.yml").read_text()
    fijada = re.search(
        r"^Pillow==(\d+)\.(\d+)\.(\d+)$", (RAIZ / "requirements.txt").read_text(), re.M
    )

    assert fijada is not None
    version = tuple(int(n) for n in fijada.groups())
    exceptuado = re.search(rf"^\s+allow-ghsas:.*{AVISO}", workflow, re.M) is not None

    assert exceptuado == (version <= (13, 0, 0))
